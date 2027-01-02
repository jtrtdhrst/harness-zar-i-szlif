# Integrations — Hermes ↔ Paperclip i utrzymywane adaptery
- `hermes-paperclip/gateway/`: źródła Hermes Gateway, Dockerfile, testy izolacji agentów.
- `hermes-paperclip/wiki/`: aktywny scoped read-only Wiki MCP.
- Wycofane w ZARI-1010: `hermes-paperclip/paperclip-core-overlay/` i `paperclip-core-review-recovery/` — niepromowany kandydat obrazu Paperclip Core i źródła patcha usunięte z `main`; historia Git zachowuje dowody, brak aktywnego konsumenta ani rollbacku.
- Wycofane w ZARI-1026: jednorazowa migracja ról Hermes-Paperclip oraz historyczny walidator E2E i evidence — brak aktywnego konsumenta runtime/CI ani wymaganego rollbacku; historia Git zachowuje dowody. Hermes Gateway, jego scoped wiki i testy bezpieczeństwa pozostają bez zmian.
Status uruchomionych procesów Hermes, uprawnień GitHub i zadań Multica wymaga odrębnego live E2E.
