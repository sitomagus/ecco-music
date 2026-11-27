# Ecco-music

Bot em Python 3.11+ com aiogram, SQLite e Chromium. Cada pessoa usa o chat privado. O HTML Aqua inclui a fonte e o fundo e gera um PNG de 1080 × 1300.

## Rodar no Windows

Extraia o ZIP e abra o PowerShell na pasta que contém bot.py.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m playwright install chromium
Copy-Item .env.example .env
notepad .env
```

Preencha BOT_TOKEN com o token criado em https://t.me/BotFather usando /newbot. Preencha LASTFM_API_KEY com a API key obtida em https://www.last.fm/api/account/create. A importação do Spotify funciona só com BOT_TOKEN. Guarde o .env no computador ou no gerenciador de segredos da hospedagem.

```powershell
.\.venv\Scripts\python bot.py
```

Mantenha uma instância em execução. Para hospedar, preserve perfis.sqlite3 em um volume persistente. O histórico importado é processado em memória. O arquivo enviado continua na conversa do Telegram.

## Experimentar

1. Abra o bot no Telegram e envie /start e /setnickname amora.
2. Use /lastfm SEU_USUARIO e /capsula 2026-03. Para registrar futuras músicas do Spotify no Last.fm, habilite Spotify Scrobbling nas configurações de aplicativos da sua conta Last.fm.
3. Para os minutos registrados pelo Spotify, use /spotify 2026-03 e envie o JSON musical da exportação do Spotify. Se houver várias partes, reúna todas as do mês em um único ZIP. Cada envio é independente. Peça os dados em https://www.spotify.com/account/privacy/.
4. /apagar remove o nome, perfil público e mês selecionado do banco. Sem apelido salvo, o card usa o primeiro nome do Telegram.

## Critérios

Mês civil no fuso America/Sao_Paulo. Sem argumento, usa o último mês completo. O mês corrente mostra o acumulado. Last.fm conta scrobbles datados, ignora o item em reprodução e pagina todo o intervalo. O visor mostra a quantidade de scrobbles, pois o histórico não informa o tempo efetivamente ouvido. O vínculo seleciona um perfil público e não comprova titularidade.

Spotify aceita o histórico normal e o estendido. Considera registros musicais com tempo positivo pelo horário de término, soma os milissegundos e exibe minutos inteiros. Rankings usam quantidade de registros, com desempate alfabético, e agrupam faixas por artista e título. As duas fontes geram cards separados. O resultado depende da cobertura do arquivo e pode diferir do ranking oficial do Spotify.
