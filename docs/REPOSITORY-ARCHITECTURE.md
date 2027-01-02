# Architektura źródeł, kontenerów i usług Coolify

## Po co ta migracja?
Historyczny korzeń repo zawierał 13 katalogów `*-mcp`, niezależne WAB, proxy edge, workery, integracje i skrypty. To prowadziło do błędnych założeń, że plik `project.yml` jest kompletną implementacją MCP. Po migracji kod i Dockerfile jednego serwera znajdują się w `mcp/<nazwa>/`. W katalogu głównym nie ma przypadkowych bliźniaczych nazw.

## Warstwy
1. `mcp/` — serwery i kod źródłowy; każdy ma UUID, Dockerfile, zależności, testy i README.
2. `gateways/` — reverse proxy, worker edge, transport i autoryzacja. Nie implementują narzędzi providera.
3. `apps/` — aplikacje (np. Plasmic WAB) z własnym cyklem wydawniczym i DB.
4. `integrations/` — Hermes Gateway z jego scoped wiki, adaptery i ich E2E, oddzielone od adapterów MCP.
5. `ops/` — podpisane wydania, katalog obrazów, zmienne źródła, systemd. Testy i kontrolery wydań były historycznie w `scripts/`; ten katalog został wycofany przez ZARI-954.
6. `ops/observability/opik/` contains the OpenCode telemetry plugin and its native Git plugin configuration. GitHub Actions tests and packages it automatically.
7. `docs/` — instrukcje i historia; `.github/workflows/` — deklaracje CI.

Dawny `workers/opik-run-enricher/` został wycofany. Jego źródło pozostaje w historii Git.

Obsolete Hermes task-runtime launcher, role-profile installer and `.hermes` provider projector were retired by ZARI-1026; the native task runtime is OpenCode (see `docs/operations/opencode-task-recovery.md` and `docs/native-multica-hermes-runtime.md`). The active Hermes Gateway image and scoped Wiki remain under `integrations/hermes-paperclip/`.

## Źródła odzyskane z działającego Coolify
- **Hindsight MCP:** domyślny `Caddyfile` identyczny bajtowo z /etc/caddy/Caddyfile działającego kontenera (ef90edbd744c6839416272652215130a79008729e1297746cb86b3b2994d34b8). Historyczny wariant 14-bankowy z PR #132 został wycofany i usunięty z repozytorium; aktywna pozostaje tylko domyślna konfiguracja.
- **Opik MCP:** kod Pythona vendored ze zainstalowanego modułu `opik_mcp` w `local/opik-mcp:3.0.7`; metadata `opik-mcp 3.0.7.dev0`, Apache-2.0 i lock 38 pakietów. Origin upstream https://github.com/comet-ml/opik-mcp. Dokładny oryginalny Git commit nie był dostępny w kontenerze (`direct_url=file:///app`). Istniejąca bramka OAuth/NGINX jest zachowana bez zmiany sekretów.
- **Coolify MCP:** PR #221 został scalony do `main`; produkcja została niezależnie od tego PR przełączona na `ghcr.io/jtrtdhrst/coolify-mcp@sha256:3680d1b58fbc6c5097ac3f525e9e1b0aaec390be0a05ab5580eba322f70d734d`, `org.opencontainers.image.revision=b0bb233c2c6ca5c1a81c38d80aa75d3fd9f9c4b9` (odczyt Docker 22.11.2026). Kontener `running:healthy`, zachowany wolumen `/data`, poprzedni bind `/app/dist/lib/oauth.js` nie występuje. To dowód uruchomionego obrazu i etykiety, NIE zatwierdzonego E2E nowego katalogu `mcp/coolify-mcp/` ani niezależnej atestacji SHA→OCI digest.
- **Pozostałe MCP:** wcześniej własne źródła w rootach repo; wszystkie przeniesione bez zmiany treści produkcyjnych obrazów i wolumenów.

## Co oznacza DONE?
`CODE_PRESENT`: plik i Dockerfile w repo. `BUILD_PASS`: CI Docker z dokładnego SHA. `PUBLISHED`: immutable OCI manifest digest w registry. `DEPLOYED`: odczyt tego samego digest w Coolify konkretnym UUID. `E2E_PASS`: uprawniony klient wykonuje rzeczywistą funkcję, a nieuprawniony jest odrzucany. Dopiero wszystkie wymagane etapy oraz rollback dają `DONE`.

## Zasady migracji ścieżek
- `mcp/<nazwa>/` to build context dla serwera, nigdy `.`.
- GitHub workflow `paths`, matrix source root, Dockerfile i Coolify base_directory muszą być zgodne.
- W `ops/mcp-images/catalog.json` pozostają dowody starych obrazów. Nie usuwać historycznych obrazów używanych przez działające kontenery.
- Nie wolno automatycznie merge/deploy omijając aktywny HOLD ZARI-213, niezależny CTO review lub COO release authorization.
- Zmiana ścieżki kodu nie wymusza restartu usługi w Coolify przed wydaniem.