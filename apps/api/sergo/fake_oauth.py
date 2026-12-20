"""Fake GitHub and Google, for development and tests only.

When the api's SERGO_OAUTH_FAKE_URL points here, the api asks this server for the token and the
user info instead of the real providers.

The code is the person: base64url(JSON {"id", "email", "verified", "name", "login"}). A test puts
the person it wants into the code and sends it to the api's callback. This server returns the
code unchanged as the token, and decodes it when asked for the user info. There is no provider
sign-in page (authorize): the test stands in for it. The code "bad" is one the provider rejects.

    python -m sergo.fake_oauth --port 8090
"""

import argparse
import base64
import json

import uvicorn
from fastapi import FastAPI, HTTPException, Request

app = FastAPI(title="fake OAuth (GitHub · Google)")


def _who(request: Request) -> dict:
    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    try:
        return json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    except ValueError:
        raise HTTPException(401, "bad token") from None


async def _token(request: Request) -> dict:
    code = (await request.form()).get("code", "")
    if code == "bad":
        # Like GitHub: an error inside a 200, to test that the api reads it as a failure too
        return {"error": "bad_verification_code"}
    return {"access_token": code, "token_type": "bearer"}


@app.post("/github/login/oauth/access_token")
async def github_token(request: Request) -> dict:
    return await _token(request)


@app.get("/github/api/user")
def github_user(request: Request) -> dict:
    who = _who(request)
    # The public email is left empty: the api must use the verified primary address from
    # /user/emails
    return {"id": who["id"], "login": who.get("login") or f"user{who['id']}", "name": who.get("name"),
            "email": None}


@app.get("/github/api/user/emails")
def github_emails(request: Request) -> list[dict]:
    who = _who(request)
    if not who.get("email"):
        return []
    return [{"email": f"noreply-{who['id']}@users.example", "primary": False, "verified": True},
            {"email": who["email"], "primary": True, "verified": who.get("verified", True)}]


@app.post("/google/token")
async def google_token(request: Request) -> dict:
    return await _token(request)


@app.get("/google/userinfo")
def google_userinfo(request: Request) -> dict:
    who = _who(request)
    return {"sub": str(who["id"]), "email": who.get("email"), "email_verified": who.get("verified", True),
            "name": who.get("name")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fake GitHub and Google for sign-in tests")
    parser.add_argument("--port", type=int, default=8090)
    uvicorn.run(app, host="0.0.0.0", port=parser.parse_args().port, log_level="warning")
