"""Narrow gRPC adapter. No endpoint overrides, REST fallback or automatic retries."""
import time
import os
import wire
from access import Stop

ENDPOINT = "codex-cloud-backend.chatgpt.com:443"
SERVICE = "/oaiproto.codex_app_server_backend.ThreadService/"
OPTIONS = (("grpc.enable_retries", 0), ("grpc.enable_http_proxy", 0),
           ("grpc.max_receive_message_length", 16 * 1024 * 1024),
           ("grpc.max_send_message_length", 16384), ("grpc.use_local_subchannel_pool", 1))
LABELS = {"UNAUTHENTICATED":"授權失效", "PERMISSION_DENIED":"帳戶或服務不允許此操作",
          "NOT_FOUND":"找不到該對話", "UNIMPLEMENTED":"此服務不支援這項操作",
          "RESOURCE_EXHAUSTED":"服務限制或回應過大", "DEADLINE_EXCEEDED":"等候逾時",
          "UNAVAILABLE":"連線失敗", "INVALID_ARGUMENT":"服務不接受此格式"}


class MissingRow(Stop):
    pass


class Cloud:
    def __init__(self, login):
        import grpc
        self._lib = grpc
        self._login = login
        self._tls = grpc.ssl_channel_credentials()
        self._sent = set()

    @property
    def account(self):
        return self._login.account

    def _call(self, action, body):
        self._login.check()
        grpc = self._lib
        # New channel and isolated connection pool for each read or write.
        headers = (("authorization", "Bearer " + self._login.bearer),
                   ("chatgpt-account-id", self.account))
        try:
            with grpc.secure_channel(ENDPOINT, self._tls, options=OPTIONS) as channel:
                return channel.unary_unary(SERVICE + action)(
                    body, metadata=headers, timeout=25, wait_for_ready=False)
        except grpc.RpcError as e:
            code = e.code().name
            if action == "ReadThread" and code == "NOT_FOUND":
                raise MissingRow("雲端查無這筆識別碼。") from None
            raise Stop(action + " 未完成，" + LABELS.get(code, "雲端服務回應異常")
                       + "（" + code + "）。") from None

    def page(self, archived, cursor):
        response = self._call("ListThreads", wire.list_request(archived, cursor))
        return wire.parse_page(response, archived)

    def read(self, key):
        row = wire.parse_read(self._call("ReadThread", wire.id_request(key)))
        if row.id != key:
            raise Stop("單筆查詢回傳不同 UUID。")
        return row

    def delete_one(self, row, permission):
        # Not in OpenAI's documented public deletion API. Single UUID only.
        if (permission.account != self.account or row not in permission.rows
                or time.monotonic() >= permission.until or row.id in self._sent):
            raise Stop("本次確認已逾期、重複或不符合原清單。")
        payload = wire.id_request(row.id)
        self._sent.add(row.id)
        if self._call("DeleteThread", payload) != b"":
            raise Stop("刪除回覆格式改變，結果待核實。")
