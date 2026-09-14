# MCP örnekleri

Repo: https://github.com/berkebeydag/hukuk-mcp

| Dosya | İstemci |
|-------|---------|
| `cursor.mcp.json` | Cursor (`.cursor/mcp.json` veya Settings → MCP) |
| `claude_desktop.mcp.json` | Claude Desktop |
| `codex.config.toml` | Codex (`~/.codex/config.toml` içine ekleyin) |
| `opencode.json` | OpenCode |

Ön koşul: [uv](https://docs.astral.sh/uv/).

Varsayılan kurulumda API anahtarı gerekmez. OpenCode Go semantik sıralama için README’deki isteğe bağlı `env` alanını ekleyin.

Güncelleme: `uvx --refresh --from git+https://github.com/berkebeydag/hukuk-mcp.git hukuk-mcp` sonra istemciyi yeniden başlatın. `check_kaynaklar` → `version` alanına bakın.
