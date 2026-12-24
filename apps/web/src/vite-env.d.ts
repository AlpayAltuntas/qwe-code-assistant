/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL: string;
  readonly VITE_API_TOKEN: string; // injected by vite.config.ts
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
