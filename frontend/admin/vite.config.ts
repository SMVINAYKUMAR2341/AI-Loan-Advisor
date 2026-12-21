import { defineConfig, loadEnv } from "vite";
import { viteApiProxy } from "../shared/viteApiProxy";
import react from "@vitejs/plugin-react-swc";
import path from "path";

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => ({
  server: {
    fs: { allow: [__dirname, path.resolve(__dirname, "../shared")] },
    host: "::",
    port: 8081,
    proxy: viteApiProxy(loadEnv(mode, __dirname, "VITE_API_URL").VITE_API_URL),
  },
  base: '/',
  plugins: [react()],
  resolve: {
    dedupe: ["react", "react-dom", "pdfjs-dist"],
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
}));
