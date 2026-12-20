# Gateways — routing i bezpieczeństwo
- `mcp-edge/`: kod HTTP/SSE Worker i proxy MCP (Cloudflare Workers + osobny Coolify edge), testy i deklaracje tras.
- `hermes-mcp-broker/`: źródło istniejącego brokera prywatnej sieci dla kontenera Hermes Lab (Coolify `hermes-openpost-mcp-proxy`, UUID `coptyslkstj2g2s9rttshkoi`). Adresy peerów, ścieżki mountów i upstreamy są danymi wdrożenia; allowlisty narzędzi i trasy pozostają w review'owanym źródle.
- Nie przechowuje implementacji providerów MCP ani sekretów. Przy każdej zmianie wymagane testy autoryzacji oraz negatywne testy tras.
- W produkcji nie nadpisuj istniejącego ruchu przez sam merge kodu.
