# Operations — wydania, mapy i konfiguracja środowiska

**To nie jest kolejna usługa Opik ani drugi katalog kodu MCP.** Z `ops/` korzystają serwery i workery. Kod Opik MCP znajduje się w `mcp/opik-mcp/`. Historyczny eksporter trace `workers/opik-run-enricher/` został usunięty; nie jest bieżącym źródłem ani aktywną rejestracją.

- `service-build-roots.json`: ścisła mapa UUID → jedyny root kodu → Dockerfile (kod gotowy ≠ produkcyjny).
- `coolify-service-registry.json`: rejestr zasobów Coolify (37 UUID; Qdrant DB zachowana, Qdrant MCP wycofany), typ źródła i przypisanie folderu.
- `mcp-images/catalog.json`: faktyczne referencje uruchomionych obrazów, SHA/digest i status potwierdzenia E2E.
- `compose-migration-candidates.json`: **niezatwierdzone** kandydaty do przepięcia Compose.
- `harness/`: mechanizmy admission, credential projection, kontroler i procedury operatora.
- `systemd/`: jednostki i kontrakty usługi, bez przechowywania poświadczeń.
- `audits/`: dowody odczytów, nie uprawnienia do deploy.

**Dla agentów:** `ops/` to inwentarz i kontrakty, nie dowód uruchomionego SHA. Sprawdź bieżące Coolify UUID, `base_directory`, `watch_paths` oraz działający obraz przed deploy. Nie przenoś `ops/` do `mcp/`, nie twórz pustych kopii katalogów obrazów vendor i nie kasuj wolumenów przy migracji źródeł. Zobacz `../AGENTS.md`.

Danych runtime i tokenów nigdy nie zapisujemy w Git.

- OpenCode Opik plugin source and its configuration live in `observability/opik/`; its existing GitHub Actions workflow tests and packages changes automatically.
