import { defineConfig } from 'orval'

// SHADOWDESK_CLIENT_DIR / SHADOWDESK_OPENAPI let `just check` regenerate into a temp dir
// and compare with the committed client (drift check, scripts/check_client_drift.py).
const outDir = process.env.SHADOWDESK_CLIENT_DIR ?? './src/api/generated'
const spec = process.env.SHADOWDESK_OPENAPI ?? './openapi.json'

// Typed API client generated from the FastAPI OpenAPI schema.
// Regenerate with `just gen-client`; never hand-write fetch types.
export default defineConfig({
  shadowdesk: {
    input: { target: spec },
    output: {
      mode: 'tags-split',
      target: `${outDir}/endpoints`,
      schemas: `${outDir}/model`,
      client: 'react-query',
      httpClient: 'fetch',
      clean: true,
    },
  },
})
