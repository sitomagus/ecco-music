import asyncio
import base64
import io
import os
import asyncpg
import time
import zipfile
from pathlib import Path

import aiohttp
from aiohttp import web
from aiogram.webhook.aiohttp_server import SimpleRequestHandler
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import BufferedInputFile, Message
from dotenv import load_dotenv
from playwright.async_api import async_playwright

from musica import Ranking, importar, periodo

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
dp = Dispatcher()
dp.message.filter(F.chat.type == "private")
help_text = """🎧 Ecco-music · Sua cápsula sonora

/setnickname amora — nome no card
/lastfm usuario — escolher perfil público
/setspotify ID — identificar seu perfil Spotify
/capsula 2026-03 — gerar com Last.fm
/spotify 2026-03 — gerar com o histórico do Spotify
/apagar — apagar seu perfil salvo

Sem mês, uso o último mês completo. Envie os comandos aqui no privado."""
jobs = asyncio.Semaphore(1)

async def salvar(uid, campo, valor):
    if campo not in {"nick", "lastfm", "spotify"}:
        raise ValueError("Campo de perfil inválido")
    await db.execute(f"""INSERT INTO ecco_music_perfis(id,{campo}) VALUES ($1,$2)
        ON CONFLICT(id) DO UPDATE SET {campo}=EXCLUDED.{campo}""", uid, valor)

async def perfil(m):
    return await db.fetchrow("SELECT * FROM ecco_music_perfis WHERE id=$1", m.from_user.id)

def argumento(m):
    partes = m.text.split(maxsplit=1)
    return partes[1].strip() if len(partes)>1 else ""

async def enviar(m, dados, legenda):
    async with jobs:
        page = await browser.new_page()
        try:
            await page.goto((ROOT / "Aqua.html").as_uri())
            await page.evaluate("() => window.eccoReady.then(() => true)")
            url = await page.evaluate("(dados) => window.renderEcco(dados)", dados)
        finally:
            await page.close()
    imagem = BufferedInputFile(base64.b64decode(url.split(",", 1)[1]), filename="Ecco-music.png")
    await m.answer_document(imagem, caption=legenda)

@dp.message(CommandStart())
@dp.message(Command("help", "ajuda"))
async def ajuda(m: Message):
    await m.answer(help_text)

@dp.message(Command("setnickname"))
async def nickname(m: Message):
    nome = argumento(m)
    if not nome or len(nome)>40 or not nome.isprintable():
        return await m.answer("Use /setnickname seguido de um apelido de até 40 caracteres.")
    await salvar(m.from_user.id, "nick", nome)
    await m.answer(f"Apelido salvo: {nome}")

@dp.message(Command("lastfm"))
async def vincular(m: Message):
    nome = argumento(m)
    if not nome or len(nome)>64 or any(c.isspace() for c in nome):
        return await m.answer("Use /lastfm com o nome do seu perfil público.")
    await salvar(m.from_user.id, "lastfm", nome)
    await m.answer(f"Perfil escolhido: {nome}. Use /capsula para gerar o card.")

last_call = 0.0
api_lock = asyncio.Lock()
async def pagina(nome, inicio, fim, numero):
    global last_call
    params = dict(method="user.getRecentTracks", user=nome, api_key=os.environ["LASTFM_API_KEY"],
                  format="json", limit=200, page=numero)
    params.update({"from":inicio-1, "to":fim})
    for tentativa in range(3):
        async with api_lock:
            await asyncio.sleep(max(0, last_call + .35 - time.monotonic()))
            last_call = time.monotonic()
            async with http.get("https://ws.audioscrobbler.com/2.0/", params=params) as resp:
                status = resp.status
                body = await resp.json(content_type=None) if status < 500 and status != 429 else {}
        if status in (429, 500, 502, 503, 504) or body.get("error") in (11, 16, 29):
            await asyncio.sleep(2**tentativa)
            continue
        if status != 200 or "recenttracks" not in body:
            raise ValueError("O Last.fm não liberou o histórico. Confira o usuário, a privacidade do perfil e a chave da API.")
        return body["recenttracks"]
    raise ValueError("O Last.fm está ocupado. Tente novamente em instantes.")

@dp.message(Command("capsula"))
async def capsula(m: Message):
    p = await perfil(m)
    if not p or not p["lastfm"]:
        return await m.answer("Primeiro escolha seu perfil com /lastfm usuario.")
    if not os.getenv("LASTFM_API_KEY"):
        return await m.answer("Configure LASTFM_API_KEY no bot para usar essa fonte.")
    try:
        inicio, fim = periodo(argumento(m))
        de = int(inicio.timestamp())
        ate = min(int(fim.timestamp()), int(time.time()))
        ranking = Ranking()
        numero = 1
        while True:
            lote = await pagina(p["lastfm"], de, ate, numero)
            for row in lote.get("track", []):
                stamp = row.get("date", {}).get("uts")
                if stamp and de <= int(stamp) < ate:
                    ranking.somar(row["artist"]["#text"], row["name"])
            if numero >= int(lote.get("@attr", {}).get("totalPages", 0)):
                break
            numero += 1
        dados = ranking.card(inicio, (p["nick"] if p else None) or m.from_user.first_name, False)
        await enviar(m, dados, f"Last.fm · {p['lastfm']} · {inicio:%m/%Y} · reproduções registradas")
    except ValueError as e:
        await m.answer(str(e))
    except (aiohttp.ClientError, TimeoutError):
        await m.answer("O Last.fm não respondeu. Tente novamente.")

@dp.message(Command("spotify"))
async def spotify(m: Message):
    try:
        inicio, _ = periodo(argumento(m))
    except ValueError as e:
        return await m.answer(str(e))
    
    await m.answer(f"Envie o arquivo com a legenda /spotify {inicio:%Y-%m}: um JSON ou um ZIP com todas as partes do mês, até 19 MB. O card usa apenas os arquivos enviados. Você pode pedir seu histórico em https://www.spotify.com/account/privacy/.")

@dp.message(F.document)
async def documento(m: Message):
    p = await perfil(m)
    partes = (m.caption or "").strip().split(maxsplit=1)
    if not partes or partes[0] != "/spotify":
        return await m.answer("Envie o histórico com a legenda /spotify AAAA-MM.")
    try:
        inicio, fim = periodo(partes[1] if len(partes) == 2 else "")
    except ValueError as e:
        return await m.answer(str(e))
    doc = m.document
    if (doc.file_size or 0)>19_000_000 or not (doc.file_name or "").lower().endswith((".zip",".json")):
        return await m.answer("Envie um JSON ou ZIP do histórico musical com até 19 MB.")
    arquivo = io.BytesIO()
    await m.bot.download(doc, destination=arquivo)

    try:
        rank = await asyncio.to_thread(importar, arquivo.getvalue(), inicio, fim)
        dados = rank.card(inicio, (p["nick"] if p else None) or m.from_user.first_name, True)
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError, OSError, zipfile.BadZipFile):
        return await m.answer("Não encontrei histórico musical válido nesse período. Confira o mês e os JSONs de streaming enviados.")
    conta = f" · {p['spotify']}" if p and p["spotify"] else ""
    await enviar(m, dados, f"Spotify{conta} · {inicio:%m/%Y} · tempo ouvido no histórico enviado")

@dp.message(Command("apagar"))
async def apagar(m: Message):
    await db.execute("DELETE FROM ecco_music_perfis WHERE id=$1", m.from_user.id)
    await m.answer("Seu perfil foi apagado do banco do Ecco-music.")


@dp.message(Command("setspotify"))
async def setspotify(m: Message):
    import re
    valor = argumento(m).split("?", 1)[0].removeprefix("https://open.spotify.com/user/").rstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", valor):
        return await m.answer("Use /setspotify seguido do ID ou link público do seu perfil.")
    await salvar(m.from_user.id, "spotify", valor)
    await m.answer("Perfil identificado. Para minutos ouvidos, envie o histórico usando /spotify.")

async def status(request):
    return web.Response(text="Ecco-music online!")

async def recursos(app):
    global db, browser, http
    import hashlib
    token = os.environ["BOT_TOKEN"]
    secret = hashlib.sha256(("ecco-webhook:" + token).encode()).hexdigest()
    base = (os.getenv("WEBHOOK_URL") or os.environ["RENDER_EXTERNAL_URL"]).rstrip("/")
    bot = app["bot"]
    async with asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=0, max_size=3,
                                   statement_cache_size=0) as db, aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=30)) as http, async_playwright() as pw:
        await db.execute("""CREATE TABLE IF NOT EXISTS ecco_music_perfis(
            id BIGINT PRIMARY KEY, nick TEXT, lastfm TEXT, spotify TEXT)""")
        browser = await pw.chromium.launch(args=["--disable-dev-shm-usage"])
        try:
            await bot.set_webhook(base + "/webhook", secret_token=secret,
                                  allowed_updates=["message"], max_connections=2)
            yield
        finally:
            await browser.close()

def servidor():
    import hashlib
    token = os.environ["BOT_TOKEN"]
    bot = Bot(token)
    app = web.Application()
    app["bot"] = bot
    app.cleanup_ctx.append(recursos)
    app.router.add_get("/", status)
    secret = hashlib.sha256(("ecco-webhook:" + token).encode()).hexdigest()
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret,
                         handle_in_background=True).register(app, path="/webhook")
    return app

if __name__ == "__main__":
    web.run_app(servidor(), host="0.0.0.0", port=int(os.getenv("PORT","10000")))
