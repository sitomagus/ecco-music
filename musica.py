"""Dados do card e leitura do histórico exportado pelo Spotify."""
import io
import json
import re
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from zoneinfo import ZoneInfo

FUSO = ZoneInfo("America/Sao_Paulo")
MESES = "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split()
LIMITE = 80 * 1024 * 1024

def periodo(texto, agora=None):
    agora = agora or datetime.now(FUSO)
    if texto:
        if not re.fullmatch(r"(?:19|20)\d\d-(?:0[1-9]|1[0-2])", texto):
            raise ValueError("Use o mês no formato AAAA-MM, por exemplo 2026-03.")
        inicio = datetime.strptime(texto, "%Y-%m").replace(tzinfo=FUSO)
    else:
        anterior = agora.replace(day=1) - timedelta(days=1)
        inicio = datetime(anterior.year, anterior.month, 1, tzinfo=FUSO)
    if inicio > agora:
        raise ValueError("Escolha um mês que já começou.")
    fim = (inicio + timedelta(days=32)).replace(day=1)
    return inicio, fim

class Ranking:
    def __init__(self):
        self.artistas = Counter()
        self.faixas = Counter()
        self.nomes = {}
        self.ms = 0

    def somar(self, artista, faixa, ms=0):
        artista, faixa = artista.strip(), faixa.strip()
        if not artista or not faixa:
            return
        a, f = artista.casefold(), faixa.casefold()
        self.nomes.setdefault(a, artista)
        self.nomes.setdefault((a, f), faixa)
        self.artistas[a] += 1
        self.faixas[a, f] += 1
        self.ms += ms

    def card(self, mes, apelido, spotify):
        if not self.faixas:
            raise ValueError("Nenhuma reprodução musical encontrada nesse mês.")
        def top(contador):
            return [self.nomes[k] for k in sorted(contador, key=lambda k: (-contador[k], k))[:5]]
        return dict(mes=MESES[mes.month-1], ano=mes.year, nickname=apelido,
                    artistas=top(self.artistas), musicas=top(self.faixas),
                    minutos=self.ms // 60000 if spotify else None,
                    scrobbles=sum(self.artistas.values()))

def arquivos(blob):
    if not zipfile.is_zipfile(io.BytesIO(blob)):
        yield blob
        return
    with zipfile.ZipFile(io.BytesIO(blob)) as pacote:
        partes = [p for p in pacote.infolist()
                  if re.fullmatch(r"(?:Streaming_History_Audio.*|StreamingHistory(?:_music)?\d*)\.json",
                                  PurePosixPath(p.filename).name, re.I)]
        if not partes:
            raise ValueError("O ZIP precisa conter os JSONs do histórico musical do Spotify.")
        if sum(p.file_size for p in partes) > LIMITE:
            raise ValueError("O histórico descompactado excede 80 MB. Envie um ZIP só com as partes do período.")
        for parte in partes:
            yield pacote.read(parte)

def importar(blob, inicio, fim):
    ranking = Ranking()
    for parte in arquivos(blob):
        linhas = json.loads(parte.decode("utf-8-sig"))
        if not isinstance(linhas, list):
            raise ValueError("Envie o JSON do histórico musical do Spotify.")
        for row in linhas:
            if not isinstance(row, dict):
                raise ValueError("Formato de histórico inválido.")
            if "ts" in row:
                artista, faixa = row.get("master_metadata_album_artist_name"), row.get("master_metadata_track_name")
                if not artista or not faixa:
                    continue
                hora = datetime.fromisoformat(row["ts"].replace("Z", "+00:00"))
                ms = row["ms_played"]
            elif "endTime" in row:
                artista, faixa = row.get("artistName"), row.get("trackName")
                if not artista or not faixa:
                    continue
                hora = datetime.strptime(row["endTime"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
                ms = row["msPlayed"]
            else:
                raise ValueError("O JSON enviado não contém histórico de streaming.")
            if inicio <= hora < fim and isinstance(ms, int) and ms > 0:
                ranking.somar(artista, faixa, ms)
    return ranking
