/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Base URL of the CloudVision API, for example `http://localhost:8000/api`. */
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
