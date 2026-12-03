import {onRequestGet} from "../public_site/functions/api/weather/[region]";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
import {canonicalCatalogPlugin} from './catalogPlugin';

export default defineConfig(() => {
  const careApiProxyTarget = process.env.VITE_CARE_API_PROXY_TARGET || "http://127.0.0.1:8765";
  const iphoneTestMode = process.env.VITE_IPHONE_TEST_MODE === "true";
  const publicCandidateMode = process.env.VITE_APP_MODE === "app_public_candidate";
  if(publicCandidateMode && iphoneTestMode)throw new Error("Public native entry cannot use the LAN TEST CSP override.");
  const appPreviewMode = new Set(["app_preview", "app_settings_preview", "app_auth_test", "app_native_release_candidate", "app_public_candidate"]).has(process.env.VITE_APP_MODE || "");
  const proxy = {
    "/api": {
      target: careApiProxyTarget,
      changeOrigin: true,
      secure: true,
    },
  };
  return {
    plugins: [
      canonicalCatalogPlugin(),
      {
        name: "iphone-test-lan-csp",
        transformIndexHtml: {order:"pre" as const,handler(html: string) {
          let transformed = iphoneTestMode ? html.replace("; upgrade-insecure-requests", "") : html;
          if (appPreviewMode) transformed = transformed
            .replace("script-src 'self' https://pay.nicepay.co.kr", "script-src 'self'")
            .replace("form-action 'self' https://pay.nicepay.co.kr", "form-action 'self'");
          if(publicCandidateMode)transformed=transformed.replace('/src/main.tsx','/src/publicMain.tsx').replace('<title>SkinAnalysis 케어안</title>','<title>뽀피</title>');
          if(appPreviewMode && process.env.NODE_ENV==="production")transformed=transformed.replace("connect-src 'self'", "connect-src 'self' https://miraylab.com/api/weather/");
          return transformed;
        }},
      },
      {
        name: "local-kma-weather",
        configureServer(server) {
          server.middlewares.use("/api/weather", async (req,res)=>{
            const region=(req.url??"").slice(1);
            const reply=await onRequestGet({params:{region},env:{KMA_SERVICE_KEY:process.env.KMA_SERVICE_KEY},
              request:new Request("http://localhost/api/weather/"),waitUntil:()=>{}});
            res.statusCode=reply.status;
            reply.headers.forEach((value,key)=>res.setHeader(key,value));
            res.end(await reply.text());
          });
        },
      },
      react(),
    ],
    server: {
      proxy,
    },
    preview: {
      proxy,
    },
    test: {
      environment: "jsdom",
      setupFiles: "./src/test/setup.ts",
      css: true,
      globals: true,
      include: ["src/**/*.test.{ts,tsx}"],
      exclude: ["e2e/**", "node_modules/**", "dist/**"],
    },
  };
});
