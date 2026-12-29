import io
import json
import base64
import threading
import time
import tempfile
from contextlib import contextmanager
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import patch
import sys

from access import scoped_login, Stop, Stdio, validate_url, Login
from cloud import Cloud, MissingRow, SERVICE, ENDPOINT
from engine import SAMPLE_ID
from wire import id_request, Row

URL = ("https://auth.openai.com/oauth/authorize?state=test&code_challenge=test"
       "&code_challenge_method=S256&redirect_uri=http%3A%2F%2F127.0.0.1%3A1455%2Fauth%2Fcallback")
PROFILE={"account":{"type":"chatgpt","email":"demo@example.invalid","workspaceName":"test"}}
ACCOUNT="unit-test-workspace"


def fixture(exp):
    payload=json.dumps({"https://api.openai.com/auth":{"chatgpt_account_id":ACCOUNT},"exp":exp})
    # Dummy text for protocol fixtures, not a valid token or set of credentials.
    return {"authMethod":"chatgpt","authToken":"mock."+base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")+".fixture"}


class LoginTests(unittest.TestCase):
    def test_url_requires_authorize_and_loopback(self):
        self.assertEqual(URL,validate_url(URL))
        for x in ("", None, URL.replace("127.0.0.1","example.invalid"),URL.replace("auth.openai.com","auth.openai.com.invalid"),
                  URL.replace("https","http"),URL.replace("S256","plain"),URL.replace("state","nostate")):
            with self.assertRaises(Stop):
                validate_url(x)

    def test_scope_and_redaction(self):
        auth=fixture(int(time.time()+800))
        ident=scoped_login(PROFILE,auth)
        self.assertEqual(ident.account,ACCOUNT)
        self.assertNotIn(auth["authToken"],repr(ident))
        self.assertNotIn("demo@",ident.label)
        for x in ({},fixture(1),dict(auth,authMethod="apikey"),dict(auth,authToken="malformed")):
            with self.assertRaises(Stop):
                scoped_login(PROFILE,x)

    def simulate(self, folder, *, saved=None, store="ephemeral", success=True):
        auth=fixture(int(time.time()+800))
        messages=[
            {"id":1,"result":{"codexHome":str(folder)}},
            {"id":2,"result":{"config":{"cli_auth_credentials_store":store}}},
            {"id":3,"result":{"account":saved}},
            {"id":4,"result":{"type":"chatgpt","loginId":"this-login","authUrl":URL}},
            {"method":"account/login/completed","params":{"loginId":"other","success":True}},
            {"method":"account/login/completed","params":{"loginId":"this-login","success":success}},
            {"id":5,"result":PROFILE},
            {"id":6,"result":auth}]
        inv=io.BytesIO()
        out=io.BytesIO(b"".join((json.dumps(m)+"\n").encode() for m in messages))
        rpc=Stdio(SimpleNamespace(stdin=inv,stdout=out),threading.Event())
        record=[]
        result=rpc.sign_in(folder,record.append,lambda url,new: url==URL)
        self.assertNotIn("mock.",str(record))
        self.assertNotIn("mock.",str(inv.getvalue()))
        self.assertNotIn(URL,str(record))
        return result

    def test_isolated_signin(self):
        with tempfile.TemporaryDirectory() as d:
            result=self.simulate(Path(d))
            self.assertEqual(result.account,ACCOUNT)

    def test_never_reuses_an_existing_session(self):
        with tempfile.TemporaryDirectory() as d:
            for opts in ({"saved":PROFILE["account"]},{"store":"file"},{"success":False}):
                with self.assertRaises(Stop):
                    self.simulate(Path(d),**opts)


class FakeError(Exception):
    def code(self):
        return SimpleNamespace(name=self.args[0])


class GrpcTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.response=b""
        self.ident=Login(ACCOUNT,"sample",int(time.time()+800),"mock")
        fake=SimpleNamespace(ssl_channel_credentials=lambda:"test-tls",secure_channel=self.channel,RpcError=FakeError)
        with patch.dict(sys.modules,grpc=fake):
            self.api=Cloud(self.ident)
        self.row=Row(SAMPLE_ID,"orchid",1,2,True)
        self.proof=SimpleNamespace(account=ACCOUNT,rows=(self.row,),until=time.monotonic()+30)

    @contextmanager
    def channel(self,target,tls,options):
        self.assertEqual(target,ENDPOINT)
        self.assertEqual(tls,"test-tls")
        self.assertEqual(dict(options)["grpc.enable_retries"],0)
        self.assertEqual(dict(options)["grpc.enable_http_proxy"],0)
        def unary(name):
            def rpc(payload,metadata,timeout,wait_for_ready):
                self.calls.append((name,payload))
                self.assertEqual(dict(metadata)["chatgpt-account-id"],ACCOUNT)
                self.assertEqual(dict(metadata)["authorization"],"Bearer mock")
                if isinstance(self.response,Exception):
                    raise self.response
                return self.response
            return rpc
        yield SimpleNamespace(unary_unary=unary)

    def test_single_envelope_once(self):
        self.api.delete_one(self.row,self.proof)
        with self.assertRaises(Stop):
            self.api.delete_one(self.row,self.proof)
        self.assertEqual(self.calls,[(SERVICE+"DeleteThread",id_request(SAMPLE_ID))])

    def test_wrong_approval_never_sends(self):
        self.proof.account="another"
        with self.assertRaises(Stop):
            self.api.delete_one(self.row,self.proof)
        self.assertFalse(self.calls)

    def test_unknown_outcome_not_retried(self):
        self.response=FakeError("DEADLINE_EXCEEDED")
        with self.assertRaises(Stop):
            self.api.delete_one(self.row,self.proof)
        with self.assertRaises(Stop):
            self.api.delete_one(self.row,self.proof)
        self.assertEqual(len(self.calls),1)

    def test_denial_is_not_absence(self):
        self.response=FakeError("PERMISSION_DENIED")
        with self.assertRaises(Stop) as err:
            self.api.read(SAMPLE_ID)
        self.assertNotIsInstance(err.exception,MissingRow)
        self.response=FakeError("NOT_FOUND")
        with self.assertRaises(MissingRow):
            self.api.read(SAMPLE_ID)

    def test_nonempty_ack_rejected(self):
        self.response=b"unexpected"
        with self.assertRaises(Stop):
            self.api.delete_one(self.row,self.proof)
        self.assertEqual(len(self.calls),1)

    def test_read_page_shape(self):
        self.response=b"\x0a\x00"
        self.assertEqual(self.api.page(True,""),([], ""))
        self.assertEqual(self.calls[0][0],SERVICE+"ListThreads")
        self.response=FakeError("NOT_FOUND")
        with self.assertRaises(Stop) as err:
            self.api.page(False,"")
        self.assertNotIsInstance(err.exception,MissingRow)
