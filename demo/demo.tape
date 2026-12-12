# Nagranie demo do README. Wymaga VHS (https://github.com/charmbracelet/vhs) i klucza w .env.
# Uruchom z głównego katalogu repo:  vhs demo/demo.tape
# Komentarze w nagraniu są po angielsku, bo VHS gubi polskie znaki przy wpisywaniu.
# Koszt jednego nagrania: ok. 0,10 USD (2 klasyfikacje na Haiku + agent na Opusie).

Output demo/demo.gif

Require uv

Set Shell "bash"
Set FontSize 15
Set Width 1280
Set Height 600
Set Padding 18
Set Theme "Catppuccin Mocha"
Set TypingSpeed 35ms
Set WindowBar Colorful

# przygotowanie (niewidoczne): krótki prompt, środowisko z uv, czysty ekran
Hide
Type "export VIRTUAL_ENV_DISABLE_PROMPT=1 PS1='\[\e[1;36m\]logtriage\[\e[0m\] $ ' && source .venv/bin/activate && clear"
Enter
Sleep 1s
Show

Type "# 1. Load tickets: invalid records are rejected before anything is sent to the API"
Enter
Sleep 600ms
Type "logtriage load data/samples/tickets.csv"
Sleep 400ms
Enter
Sleep 3s

Type "clear"
Enter
Type "# 2. Fast classification with Claude Haiku 5.5 (~$0.0003 per ticket)"
Enter
Sleep 600ms
Type "logtriage classify data/samples/tickets.csv --id INC-1001 INC-1003"
Sleep 400ms
Enter
Wait+Screen@60s /koszt:/
Sleep 4s

Type "clear"
Enter
Type "# 3. INC-1001 is uncertain. The agent (Claude Opus 5.5) searches logs and checks services itself"
Enter
Sleep 600ms
Type "logtriage -v triage data/samples/logs.json data/samples/tickets.csv --id INC-1001"
Sleep 400ms
Enter
Wait+Screen@180s /przebieg:/
Sleep 6s
