import asyncio
import base64
import io
import os
import sqlite3
import time
import zipfile
from pathlib import Path

import aiohttp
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
/capsula 2026-03 — gerar com Last.fm
/spotify 2026-03 — gerar com o histórico do Spotify
/apagar — apagar seu perfil salvo

Sem mês, uso o último mês completo. Envie os comandos aqui no privado."""
jobs = asyncio.Semaphore(2)

def salvar(uid, **campos):
    with db:
        db.execute("INSERT OR IGNORE INTO perfis(id) VALUES (?)", (uid,))
        for campo, valor in campos.items():
            assert campo in {"nick", "lastfm", "mes_spotify"}
            db.execute(f"UPDATE perfis SET {campo}=? WHERE id=?", (valor, uid))

def perfil(m):
    return db.execute("SELECT * FROM perfis WHERE id=?", (m.from_user.id,)).fetchone()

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
    salvar(m.from_user.id, nick=nome)
    await m.answer(f"Apelido salvo: {nome}")

@dp.message(Command("lastfm"))
async def vincular(m: Message):
    nome = argumento(m)
    if not nome or len(nome)>64 or any(c.isspace() for c in nome):
        return await m.answer("Use /lastfm com o nome do seu perfil público.")
    salvar(m.from_user.id, lastfm=nome)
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
    p = perfil(m)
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
        dados = ranking.card(inicio, p["nick"] or m.from_user.first_name, False)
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
    salvar(m.from_user.id, mes_spotify=inicio.strftime("%Y-%m"))
    await m.answer(f"Envie o histórico musical para {inicio:%m/%Y}: um JSON ou um ZIP com todas as partes do mês, até 19 MB. O card usa apenas os arquivos enviados. Você pode pedir seu histórico em https://www.spotify.com/account/privacy/.")

@dp.message(F.document)
async def documento(m: Message):
    p = perfil(m)
    if not p or not p["mes_spotify"]:
        return await m.answer("Escolha o mês com /spotify AAAA-MM antes de enviar o histórico.")
    doc = m.document
    if (doc.file_size or 0)>19_000_000 or not (doc.file_name or "").lower().endswith((".zip",".json")):
        return await m.answer("Envie um JSON ou ZIP do histórico musical com até 19 MB.")
    arquivo = io.BytesIO()
    await m.bot.download(doc, destination=arquivo)
    inicio, fim = periodo(p["mes_spotify"])
    try:
        rank = await asyncio.to_thread(importar, arquivo.getvalue(), inicio, fim)
        dados = rank.card(inicio, p["nick"] or m.from_user.first_name, True)
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError, OSError, zipfile.BadZipFile):
        return await m.answer("Não encontrei histórico musical válido nesse período. Confira o mês e os JSONs de streaming enviados.")
    await enviar(m, dados, f"Spotify · {inicio:%m/%Y} · tempo ouvido no histórico enviado")

@dp.message(Command("apagar"))
async def apagar(m: Message):
    with db:
        db.execute("DELETE FROM perfis WHERE id=?", (m.from_user.id,))
    await m.answer("Seu perfil foi apagado do banco do Ecco-music.")

async def main():
    global db, browser, http
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("Preencha BOT_TOKEN no arquivo .env.")
    db = sqlite3.connect(ROOT / "perfis.sqlite3")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS perfis(id INTEGER PRIMARY KEY, nick TEXT, lastfm TEXT, mes_spotify TEXT)")
    try:
        async with Bot(token) as bot, aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session, async_playwright() as pw:
            http = session
            browser = await pw.chromium.launch()
            try:
                await dp.start_polling(bot, close_bot_session=False)
            finally:
                await browser.close()
    finally:
        db.close()

if __name__ == "__main__":
    asyncio.run(main())
