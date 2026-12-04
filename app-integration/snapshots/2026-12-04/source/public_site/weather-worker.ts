import { onRequestGet } from "./functions/api/weather/[region]";

type WeatherEnvironment = {
  ASSETS: { fetch(request: Request): Promise<Response> };
  KMA_SERVICE_KEY?: string;
};

export default {
  fetch(request: Request, env: WeatherEnvironment, ctx: { waitUntil(work: Promise<unknown>): void }) {
    const { pathname } = new URL(request.url);
    const prefix = "/api/weather/";
    if (!pathname.startsWith(prefix)) return env.ASSETS.fetch(request);
    if (request.method !== "GET") {
      return new Response(null, { status: 405, headers: { Allow: "GET" } });
    }
    return onRequestGet({
      request,
      env,
      params: { region: pathname.slice(prefix.length) },
      waitUntil: ctx.waitUntil.bind(ctx),
    });
  },
};
