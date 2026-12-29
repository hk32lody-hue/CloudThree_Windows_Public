"""End-to-end synthetic test with the real codec and a fake unary gRPC transport."""
from contextlib import contextmanager
from types import SimpleNamespace
import sys
import threading
import time
import unittest
from unittest.mock import patch
import engine
import cloud
import access
from test_wire import num, field, page, read
from test_engine import fixtures, uid
from test_access import FakeError
from wire import Row


class FullFlow(unittest.TestCase):
    def test_round_trip_and_exclusive_scope(self):
        matches=fixtures()[:3]
        keep=[Row(uid(n),"unrelated",1760000000,1760001000,n%2==0,session=uid(n+100))
              for n in range(20,26)]
        records={r.id:r for r in matches+keep}
        sent=[]

        def encode(r):
            return (num(5,r.created)+field(14,r.id)+field(17,r.title)+field(18,"codex_cloud")
                    +field(27,r.session)+field(29,field(2,b""))+field(30,"user")+num(32,r.updated))
        @contextmanager
        def transport(address,tls,options):
            self.assertEqual(address,"codex-cloud-backend.chatgpt.com:443")
            def unary(method):
                def send(payload,**kwargs):
                    prefix="/oaiproto.codex_app_server_backend.ThreadService/"
                    if method==prefix+"ListThreads":
                        self.assertIn(payload,[bytes.fromhex("10641802200228003200"),bytes.fromhex("10641802200228013200")])
                        return page(*(encode(r) for r in records.values() if r.archived==bool(payload[-3])))
                    self.assertEqual(payload[:2],b"\x0a\x24")
                    key=payload[2:].decode("ascii")
                    if method==prefix+"ReadThread":
                        if key not in records:
                            raise FakeError("NOT_FOUND")
                        row=records[key]
                        return read(encode(row),int(row.archived))
                    self.assertEqual(method,prefix+"DeleteThread")
                    self.assertIn(key,[x.id for x in matches])
                    sent.append(key)
                    del records[key]
                    return b""
                return send
            yield SimpleNamespace(unary_unary=unary)
        grpc=SimpleNamespace(ssl_channel_credentials=lambda:object(),secure_channel=transport,RpcError=FakeError)
        with patch.dict(sys.modules,grpc=grpc):
            client=cloud.Cloud(access.Login("sample","Demo",int(time.time()+600),"fixture"))
            stop=threading.Event()
            review=engine.scan(client,lambda x:None,stop,engine.DEMO)
            self.assertTrue(review.ready)
            self.assertEqual(sent,[])
            permission=engine.approve(review,(True,)*3,("",)*3,engine.PHRASE,True)
            self.assertEqual(sent,[])
            result=engine.execute(client,permission,lambda x:None,stop,lambda *a:None)
            self.assertEqual(sent,[r.id for r in matches])
            self.assertEqual(result.completed,tuple(r.title for r in matches))
            self.assertEqual(records,{r.id:r for r in keep})
