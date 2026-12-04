import regions from "../../../weather-regions.json";
import { isDaytimeUvSlot, uvSlotDuration } from "../../../weather-uv";

const hour = 3_600_000;
const prefix = "https://apis.data.go.kr/1360000/";
const stamp = (ms:number) => new Date(ms + 9 * hour).toISOString().slice(0,13).replace(/[-T:]/g,"");
type Item = Record<string, string | number>;
type FeedStatus = "ok" | "empty" | "auth" | "quota" | "unavailable";
const precipitationLabels: Partial<Record<number, string>> = {
  1: "비", 2: "비·눈", 3: "눈", 5: "빗방울", 6: "빗방울·눈날림", 7: "눈날림",
};
const skyLabels: Partial<Record<number, string>> = { 1: "맑음", 3: "구름 많음", 4: "흐림" };
const source = {
  name: "기상청",
  observationAndForecast: "https://www.data.go.kr/data/15084084/openapi.do",
  uvForecast: "https://www.data.go.kr/data/15085288/openapi.do",
};

async function items(path:string, key:string, params:Record<string,string>):Promise<{ rows: Item[]; status: FeedStatus }> {
  const url = new URL(prefix + path);
  url.search = new URLSearchParams({serviceKey:key, dataType:"JSON", pageNo:"1", numOfRows:"20", ...params}).toString();
  try {
    // Workers supports manual redirects. Never forward the service key to a redirect target.
    const response = await fetch(url, {signal:AbortSignal.timeout(4500), redirect:"manual"});
    if (response.status === 401 || response.status === 403) return { rows: [], status: "auth" };
    if (response.status === 429) return { rows: [], status: "quota" };
    const payload = await response.json();
    const result = payload.response;
    const code = String(result?.header?.resultCode ?? payload.OpenAPI_ServiceResponse?.cmmMsgHeader?.returnReasonCode);
    if (["20", "21", "30", "31", "32"].includes(code)) return { rows: [], status: "auth" };
    if (code === "22") return { rows: [], status: "quota" };
    if (code === "03") return { rows: [], status: "empty" };
    if (!response.ok || code !== "00") return { rows: [], status: "unavailable" };
    const rows = result?.body?.items?.item;
    return Array.isArray(rows) && rows.length ? { rows, status: "ok" } : { rows: [], status: "empty" };
  } catch {
    return { rows: [], status: "unavailable" };
  }
}

function number(value:unknown) {
  if ((typeof value !== "string" && typeof value !== "number") || String(value).trim() === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export async function readWeather(region:string, key:string, now=Date.now(), onStatus?: (status: string) => void) {
  if (!Object.hasOwn(regions,region)) return null;
  const {area,x,y} = regions[region as keyof typeof regions];
  const grid = { nx: String(x), ny: String(y) };
  const observationTime = Math.floor((now - 40 * 60_000) / hour) * hour;
  const base = stamp(observationTime);
  // Use the most recent published 06/18 KST cycle, allowing time for delivery.
  const sixKst = Date.UTC(1970,0,1,6-9);
  const uvTime = sixKst + Math.floor((now - 30*60_000 - sixKst)/(12*hour))*12*hour;
  const issue = stamp(uvTime);
  // The forecast is issued at :30. Allow 15 minutes for delivery.
  const skyIssue = Math.floor((now - 45 * 60_000) / hour) * hour;
  const skyBase = stamp(skyIssue);
  const skyTarget = Math.max(Math.floor(now / hour) * hour, skyIssue + hour);
  const skyTargetStamp = stamp(skyTarget);
  const [observationFeed, uvFeed, skyFeed] = await Promise.all([
    items("VilageFcstInfoService_2.0/getUltraSrtNcst", key, {
      ...grid, base_date: base.slice(0, 8), base_time: base.slice(8) + "00",
    }),
    items("LivingWthrIdxServiceV5/getUVIdxV5", key, { areaNo: area, time: issue }),
    items("VilageFcstInfoService_2.0/getUltraSrtFcst", key, {
      ...grid, base_date: skyBase.slice(0, 8), base_time: skyBase.slice(8) + "30", numOfRows: "100",
    }),
  ]);
  const observations = observationFeed.rows;
  const forecasts = uvFeed.rows;
  const skyForecast = skyFeed.rows;
  onStatus?.(`observation=${observationFeed.status}, forecast=${skyFeed.status}, uv=${uvFeed.status}`);
  const currentObservations = observations.filter(item =>
    String(item.baseDate) === base.slice(0, 8)
    && String(item.baseTime).padStart(4, "0") === base.slice(8) + "00");
  const temperature = number(currentObservations.find(item => item.category === "T1H")?.obsrValue);
  const humidity = number(currentObservations.find(item => item.category === "REH")?.obsrValue);
  const observedPrecipitation = number(currentObservations.find(item => item.category === "PTY")?.obsrValue);
  // The live gateway can label an HH30 request with the cycle's HH00 base time.
  const forecastBaseTimes = [skyBase.slice(8) + "30", skyBase.slice(8) + "00"];
  const forecastAtTarget = skyForecast.filter(item =>
    String(item.baseDate) === skyBase.slice(0, 8)
    && String(item.fcstDate) === skyTargetStamp.slice(0, 8)
    && String(item.fcstTime).padStart(4, "0") === skyTargetStamp.slice(8) + "00");
  // Keep both values from the same issue. Use the requested base label if present.
  const matchingSky = forecastBaseTimes
    .map(time => forecastAtTarget.filter(item => String(item.baseTime).padStart(4, "0") === time))
    .find(rows => rows.some(item => item.category === "SKY" || item.category === "PTY")) ?? [];
  const forecastPrecipitation = number(matchingSky.find(item => item.category === "PTY")?.fcstValue);
  const forecastSky = number(matchingSky.find(item => item.category === "SKY")?.fcstValue);
  const observedLabel = precipitationLabels[observedPrecipitation ?? -1];
  // A clear-sky label requires a matching forecast with an explicit no-precipitation code.
  const forecastLabel = forecastPrecipitation === 0
    ? skyLabels[forecastSky ?? -1]
    : precipitationLabels[forecastPrecipitation ?? -1];
  const condition = observedLabel ? { label: observedLabel, forecastAt: null }
    : forecastLabel ? { label: forecastLabel, forecastAt: skyTarget } : null;
  const row = forecasts.find(r=>String(r.areaNo)===area && String(r.date)===issue);
  const uv = [];
  for (let offset=0; row && offset<=48; offset+=3) {
    const time = uvTime + offset*hour;
    const index = number(row["h"+offset]);
    if (time + uvSlotDuration > now && time < now + 24 * hour && isDaytimeUvSlot(time)
      && index !== null && index >= 0 && Number.isInteger(index))
      uv.push({time,index});
  }
  const temp = temperature !== null && temperature > -90 && temperature < 70 ? temperature : null;
  const relativeHumidity = humidity !== null && humidity >= 0 && humidity <= 100 ? humidity : null;
  return temp !== null || relativeHumidity !== null || condition || uv.length
    ? { region, temperature: temp, humidity: relativeHumidity, condition, observedAt: observationTime, uv }
    : null;
}

export async function onRequestGet({params,env,request,waitUntil}:{
  params:{region:string};env:{KMA_SERVICE_KEY?:string};request:Request;waitUntil:(work:Promise<unknown>)=>void;
}) {
  const region=params.region;
  const headers={"Access-Control-Allow-Origin":"*","Cache-Control":"no-store"};
  if (!Object.hasOwn(regions,region)) return new Response(null,{status:404,headers});
  const storedKey = env.KMA_SERVICE_KEY?.trim();
  if (!storedKey) return new Response(null, { status: 503, headers: { ...headers, "X-Weather-Status": "not-configured" } });
  let key: string;
  try {
    // The portal offers both raw and percent-encoded versions of the same key.
    key = decodeURIComponent(storedKey);
  } catch {
    return new Response(null, { status: 503, headers: { ...headers, "X-Weather-Status": "invalid-key-format" } });
  }
  // Canonical public cache key contains only the selected city.
  const cache=(globalThis.caches as CacheStorage & {default?:Cache} | undefined)?.default;
  const cacheKey=new URL("/api/weather/"+region+"?v=3",request.url).href;
  const hit=await cache?.match(cacheKey);
  if (hit) return hit;
  let feedStatus = "unavailable";
  const report=await readWeather(region,key,Date.now(), status => { feedStatus = status; });
  const responseHeaders = { ...headers, "X-Weather-Status": feedStatus };
  if (!report) return new Response(null,{status:503,headers:responseHeaders});
  const complete = report.temperature !== null && report.humidity !== null && report.condition && report.uv.length;
  const response=Response.json({...report,source},{headers:{...responseHeaders,"Cache-Control":`public, max-age=${complete ? 600 : 60}`}});
  if (cache) waitUntil(cache.put(cacheKey,response.clone()));
  return response;
}
