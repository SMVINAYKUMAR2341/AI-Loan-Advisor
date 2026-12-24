import { defineConfig, loadEnv } from "vite";
import { viteApiProxy } from "../shared/viteApiProxy";
import react from "@vitejs/plugin-react-swc";
import path from "path";
import { componentTagger } from "lovable-tagger";

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => ({
  server: {
    fs: { allow: [__dirname, path.resolve(__dirname, "../shared")] },
    host: "0.0.0.0",
    port: 8080,
    watch: { ignored: ["**/dist/**"] },
    proxy: viteApiProxy(loadEnv(mode, __dirname, "VITE_API_URL").VITE_API_URL),
    allowedHosts: (loadEnv(mode, __dirname, "DEV_TUNNEL_HOST").DEV_TUNNEL_HOST || "").split(",").map(host => host.trim()).filter(Boolean),
  },
  plugins: [react(), mode === "development" && componentTagger()].filter(Boolean),
  resolve: {
    dedupe: ["react", "react-dom", "pdfjs-dist"],
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
}));
