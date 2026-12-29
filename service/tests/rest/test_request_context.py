import json

import pytest
from fastapi import HTTPException

from app.auth.channel import derive_rest_keys, seal_envelope
from app.auth.session import SessionStore
from app.rest.secure import SecureRequest, open_request, seal_response
from tests.rest._sealed import T0, TTL, open_resp, seal_req


@pytest.mark.parametrize("change", [
    {"role": "server"}, {"route": "GET /user/me"}, {"route": "POST /user/logout"},
    {"sid": "different"}, {"protocol": "other"}, {"data": []},
])
def test_request_must_match_context_before_consuming_sequence(change):
    store = SessionStore(TTL)
    sid, session = store.create("a", "Alice", T0, uid=1, confirmed=False)
    body = dict(protocol="rest-v1", role="client", sid=sid, route="POST /user/me", data={})
    body.update(change)
    frame = seal_envelope(*derive_rest_keys(session.token), 1, json.dumps(body).encode())
    with pytest.raises(HTTPException) as error:
        open_request(store, SecureRequest(sid=sid, frame=frame.hex()), T0, "/user/me")
    assert error.value.status_code == 401 and not session.confirmed
    open_request(store, seal_req("/user/me", sid, session, 1, {}), T0, "/user/me")
    assert session.confirmed


def test_concurrent_requests_keep_their_own_response_context():
    store = SessionStore(TTL)
    sid, session = store.create("a", "Alice", T0, uid=1)
    calls = [("/user/me", 1), ("/hands", 2)]
    contexts = []
    for path, seq in calls:
        request = seal_req(path, sid, session, seq, {"k": seq})
        _, context, data = open_request(store, request, T0, path)
        contexts.append(context)
        assert data == {"k": seq}
    for (path, seq), context in reversed(list(zip(calls, contexts))):
        response = seal_response(session, context, {"value": seq})
        assert open_resp(path, sid, session, response) == (seq, {"value": seq})
