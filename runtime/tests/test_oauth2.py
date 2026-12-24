from unittest import TestCase
from unittest.mock import AsyncMock, MagicMock, patch

import orjson
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from anyforce.api.security.oauth2 import OAuth2


class OAuth2Test(TestCase):
    def setUp(self):
        oauth = OAuth2("https://keycloak.example/", "dashboard", "test")
        self.verify = AsyncMock(return_value={"user": "dashboard-user"})
        router = APIRouter(prefix="/api")
        oauth.bind(router, True, self.verify)
        app = FastAPI()
        app.add_middleware(SessionMiddleware, secret_key="test")
        app.include_router(router)
        self.client = TestClient(app, raise_server_exceptions=False)
        userinfo = patch.object(oauth, "userinfo", return_value={"sub": "test-user"})
        self.userinfo = userinfo.start()
        self.addCleanup(userinfo.stop)

    def request_callback(self, status_code: int, token_response: AsyncMock):
        with patch(
            "anyforce.api.security.oauth2.aiohttp.ClientSession"
        ) as client_session:
            session = MagicMock()
            client_session.return_value.__aenter__.return_value = session
            response = session.post.return_value.__aenter__.return_value
            response.status = status_code
            response.json = token_response
            return self.client.get("/api/auth", params={"code": "test-code"})

    def test_rejected_token_exchange(self):
        payload = {"error": "invalid_grant", "error_description": "Code not valid"}
        token_response = AsyncMock(return_value=payload)
        result = self.request_callback(400, token_response)

        self.assertEqual(result.status_code, 401)
        self.assertNotIn("Code not valid", result.text)
        self.assertNotIn("set-cookie", result.headers)
        token_response.assert_not_awaited()
        self.userinfo.assert_not_awaited()
        self.verify.assert_not_awaited()

    def test_unavailable_token_endpoint(self):
        result = self.request_callback(503, AsyncMock())

        self.assertEqual(result.status_code, 502)
        self.userinfo.assert_not_awaited()
        self.verify.assert_not_awaited()

    def test_invalid_token_json(self):
        result = self.request_callback(
            200, AsyncMock(side_effect=orjson.JSONDecodeError("Invalid JSON", "", 0))
        )

        self.assertEqual(result.status_code, 401)
        self.userinfo.assert_not_awaited()

    def test_successful_token_exchange(self):
        result = self.request_callback(
            200,
            AsyncMock(
                return_value={"access_token": "access-token", "id_token": "id-token"},
            ),
        )

        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {"user": "dashboard-user"})
        self.assertIn("session", result.cookies)
        self.userinfo.assert_awaited_once_with("access-token")
