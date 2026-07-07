import os
import threading
import asyncio
import secrets
import time
from datetime import datetime

import pytz
from flask import Flask, request, redirect, url_for, session

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError, FloodWaitError
from telethon.tl.functions.account import UpdateProfileRequest

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", secrets.token_hex(16))

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]

# اختیاری: اگه بذارید، قبل از فرم شماره تلفن یه رمز ساده می‌پرسه (امنیت بیشتر).
ACCESS_CODE = os.environ.get("ACCESS_CODE", "")

UPDATE_INTERVAL = int(os.environ.get("UPDATE_INTERVAL", "30"))
TARGET_FIELD = os.environ.get("TARGET_FIELD", "last").lower()  # "first" یا "last"
TEHRAN_TZ = pytz.timezone("Asia/Tehran")

loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()


def run_async(coro):
    return asyncio.run_coroutine_threadsafe(coro, loop).result()


pending = {}          # token -> در حال لاگین
state = {
    "running": False,
    "last_update": None,
    "session_string": None,
    "error": None,
}


def clock_text():
    now = datetime.now(TEHRAN_TZ)
    return f"🕐 {now.strftime('%H:%M:%S')}"


def start_updater(client):
    """این تابع همیشه در بک‌گراند اجرا می‌شه و اسم رو آپدیت می‌کنه."""
    async def loop_body():
        me = await client.get_me()
        base_first = me.first_name or ""
        base_last = me.last_name or ""
        state["running"] = True
        while True:
            text = clock_text()
            try:
                if TARGET_FIELD == "first":
                    await client(UpdateProfileRequest(first_name=text, last_name=base_last))
                else:
                    await client(UpdateProfileRequest(first_name=base_first, last_name=text))
                state["last_update"] = text
                state["error"] = None
            except FloodWaitError as e:
                state["error"] = f"FloodWait: {e.seconds}s"
                await asyncio.sleep(e.seconds + 5)
                continue
            except Exception as e:
                state["error"] = str(e)
            await asyncio.sleep(UPDATE_INTERVAL)

    asyncio.run_coroutine_threadsafe(loop_body(), loop)


# اگر قبلاً یک‌بار لاگین کرده باشید و STRING_SESSION رو ذخیره کرده باشید،
# با روشن‌شدن سرویس، خودش بدون نیاز به لاگین دوباره کار رو شروع می‌کنه.
_existing_session = os.environ.get("STRING_SESSION", "")
if _existing_session:
    _client = TelegramClient(StringSession(_existing_session), API_ID, API_HASH, loop=loop)
    run_async(_client.connect())
    start_updater(_client)


STYLE = """
<style>
body{font-family:sans-serif;max-width:480px;margin:40px auto;padding:0 16px;direction:rtl;text-align:right}
input{width:100%;padding:10px;margin:8px 0;font-size:16px;box-sizing:border-box}
button{padding:12px 24px;font-size:16px;width:100%;margin-top:8px}
textarea{width:100%;font-size:13px;padding:8px;box-sizing:border-box}
.ok{color:#0a7d2c}.err{color:#b00020}
</style>
"""


@app.route("/", methods=["GET", "POST"])
def home():
    # اگه ربات از قبل (چه از STRING_SESSION، چه از لاگین همین نشست) در حال اجراست:
    if state["running"]:
        return f"""
        <html><head>{STYLE}</head><body>
        <h2 class="ok">ربات فعاله ✅</h2>
        <p>آخرین آپدیت اسم: {state["last_update"] or "..."}</p>
        {'<p class="err">خطای اخیر: ' + state["error"] + '</p>' if state["error"] else ''}
        {"<p>برای این‌که بعد از هر ری‌استارت سرویس نیازی به لاگین دوباره نباشه، "
         "این رشته رو به‌عنوان متغیر <b>STRING_SESSION</b> در Variables اضافه کنید:</p>"
         "<textarea rows='6' onclick='this.select()' readonly>" + state["session_string"] + "</textarea>"
         if state["session_string"] else ""}
        <p><small>این صفحه رو هر وقت خواستید رفرش کنید تا وضعیت آپدیت بشه.</small></p>
        </body></html>
        """

    if ACCESS_CODE and session.get("access_ok") != True:
        if request.method == "POST" and request.form.get("access_code") == ACCESS_CODE:
            session["access_ok"] = True
            return redirect(url_for("home"))
        return f"""
        <html><head>{STYLE}</head><body>
        <h2>رمز دسترسی</h2>
        <form method="post">
          <input type="password" name="access_code" placeholder="رمز" required autofocus>
          <button type="submit">ورود</button>
        </form>
        </body></html>
        """

    if request.method == "POST":
        phone = request.form["phone"].strip()
        token = secrets.token_hex(8)
        client = TelegramClient(StringSession(), API_ID, API_HASH, loop=loop)
        run_async(client.connect())
        sent = run_async(client.send_code_request(phone))
        pending[token] = {"client": client, "phone": phone, "phone_code_hash": sent.phone_code_hash}
        session["token"] = token
        return redirect(url_for("verify"))

    return f"""
    <html><head>{STYLE}</head><body>
    <h2>راه‌اندازی ربات سلف‌تایم</h2>
    <p>شماره تلفن تلگرام‌تون رو با کد کشور وارد کنید:</p>
    <form method="post">
      <input name="phone" placeholder="+98912xxxxxxx" required autofocus>
      <button type="submit">ارسال کد تایید</button>
    </form>
    </body></html>
    """


@app.route("/verify", methods=["GET", "POST"])
def verify():
    token = session.get("token")
    if not token or token not in pending:
        return redirect(url_for("home"))
    data = pending[token]
    client = data["client"]

    if request.method == "POST":
        code = request.form.get("code", "").strip()
        password = request.form.get("password", "").strip()
        try:
            if password:
                run_async(client.sign_in(password=password))
            else:
                run_async(client.sign_in(phone=data["phone"], code=code, phone_code_hash=data["phone_code_hash"]))
        except SessionPasswordNeededError:
            return f"""
            <html><head>{STYLE}</head><body>
            <h2>رمز دو مرحله‌ای</h2>
            <form method="post">
              <input type="password" name="password" placeholder="رمز دو مرحله‌ای" required autofocus>
              <button type="submit">تایید</button>
            </form>
            </body></html>
            """
        except Exception as e:
            return f"""<html><head>{STYLE}</head><body><p class="err">خطا: {e}</p>
            <a href="{url_for('home')}">تلاش دوباره</a></body></html>"""

        state["session_string"] = client.session.save()
        del pending[token]
        start_updater(client)
        time.sleep(1)  # فرصت برای اولین آپدیت
        return redirect(url_for("home"))

    return f"""
    <html><head>{STYLE}</head><body>
    <h2>کد تایید</h2>
    <p>کدی که همین الان تلگرام براتون فرستاده رو وارد کنید:</p>
    <form method="post">
      <input name="code" required autofocus>
      <button type="submit">تایید</button>
    </form>
    </body></html>
    """


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
