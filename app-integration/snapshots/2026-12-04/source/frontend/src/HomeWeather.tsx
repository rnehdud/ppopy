import { useEffect, useState } from "react";
import regions from "../../public_site/weather-regions.json";
import { isDaytimeUvSlot, uvSlotDuration } from "../../public_site/weather-uv";
import { locateWeatherRegion, type WeatherRegion } from "./homeWeatherLocation";

type WeatherForecast = { time: number; index: number };
type WeatherCondition = { label: string; forecastAt: number | null };
type WeatherReport = {
  region: WeatherRegion;
  temperature: number | null;
  humidity: number | null;
  condition: WeatherCondition | null;
  observedAt: number;
  uv: WeatherForecast[];
};
const defaultRegion: WeatherRegion = "seoul";
const cacheDuration = 10 * 60_000;
const cache = new Map<WeatherRegion, { until: number; report: WeatherReport | null }>();
const pending = new Map<WeatherRegion, Promise<WeatherReport | null>>();
const clock = new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", hour: "numeric", hour12: true });
const uvLabel = (index: number) => {
  if (index >= 11) return "위험";
  if (index >= 8) return "매우 높음";
  if (index >= 6) return "높음";
  if (index >= 3) return "보통";
  return "낮음";
};

function reportFor(region: WeatherRegion): Promise<WeatherReport | null> {
  const cached = cache.get(region);
  if (cached && cached.until > Date.now()) return Promise.resolve(cached.report);
  const running = pending.get(region);
  if (running) return running;

  const base = import.meta.env.DEV ? "" : "https://miraylab.com";
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 6000);
  const load = fetch(base + "/api/weather/" + region, {
    credentials: "omit",
    referrerPolicy: "no-referrer",
    redirect: "error",
    signal: controller.signal,
  }).then(async response => {
    if (!response.ok) return null;
    const data = await response.json() as WeatherReport;
    if (data?.region !== region || !Number.isFinite(data.observedAt) || !Array.isArray(data.uv)
        || !data.uv.every(forecast => forecast && Number.isFinite(forecast.time)
          && Number.isInteger(forecast.index) && forecast.index >= 0)) return null;

    const humidity = typeof data.humidity === "number" && data.humidity >= 0 && data.humidity <= 100
      ? data.humidity : null;
    const temperature = Number.isFinite(data.temperature) ? data.temperature : null;
    const condition = data.condition && typeof data.condition.label === "string"
      && data.condition.label.length > 0 && data.condition.label.length <= 16
      && (data.condition.forecastAt === null || Number.isFinite(data.condition.forecastAt))
      ? data.condition : null;
    return { region, observedAt: data.observedAt, uv: data.uv, temperature, humidity, condition };
  }).catch(() => null).then(report => {
    cache.set(region, { report, until: Date.now() + (report ? cacheDuration : 60_000) });
    window.clearTimeout(timer);
    pending.delete(region);
    return report;
  });
  pending.set(region, load);
  return load;
}

export default function HomeWeather() {
  const [report, setReport] = useState<WeatherReport | null>(null);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    let active = true;
    let busy = false;
    const refresh = async () => {
      if (document.hidden || busy) return;
      busy = true;
      try {
        // The home screen checks existing permission without showing an OS prompt.
        const location = await locateWeatherRegion(false);
        if (!active) return;
        const region = location.status === "located" ? location.region : defaultRegion;
        setReport(current => current?.region === region ? current : null);
        const nextReport = await reportFor(region);
        if (active) {
          setNow(Date.now());
          setReport(nextReport);
        }
      } finally {
        busy = false;
      }
    };
    const refreshSilently = () => {
      setNow(Date.now());
      void refresh();
    };
    let boundaryTimer: number;
    const updateAtBoundary = () => {
      const time = Date.now();
      setNow(time);
      boundaryTimer = window.setTimeout(updateAtBoundary, uvSlotDuration - time % uvSlotDuration);
    };
    updateAtBoundary();
    refreshSilently();
    document.addEventListener("visibilitychange", refreshSilently);
    const timer = window.setInterval(refreshSilently, cacheDuration);
    return () => {
      active = false;
      window.clearTimeout(boundaryTimer);
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshSilently);
    };
  }, []);

  if (!report) return null;
  const currentUv = report.uv.find(({ time }) =>
    isDaytimeUvSlot(time) && time <= now && now < time + uvSlotDuration);
  const hasRecentObservation = report.observedAt <= now && now - report.observedAt <= 2 * 60 * 60_000;
  const temperature = hasRecentObservation ? report.temperature : null;
  const humidity = hasRecentObservation ? report.humidity : null;
  const condition = report.condition;
  const forecastAt = condition?.forecastAt ?? null;
  const weatherCondition = condition && (forecastAt === null ? hasRecentObservation
    : Math.abs(now - forecastAt) < 60 * 60_000) ? condition.label : null;
  if (temperature === null && humidity === null && !weatherCondition && !currentUv) return null;
  const observed = `${clock.format(report.observedAt)} 관측`;

  return <div className="home-weather" role="group" aria-label="날씨 요약">
    <div className="home-weather-current">
      {temperature !== null && <strong className="home-weather-temperature" title={observed}>{temperature}°C</strong>}
      {weatherCondition && <span title={forecastAt === null ? observed : "초단기예보"}>
        {forecastAt !== null && forecastAt > now && `${clock.format(forecastAt)} `}
        <b>{weatherCondition}</b>{forecastAt !== null && " 예보"}
      </span>}
      <small className="home-weather-region">{regions[report.region].label} 기준</small>
    </div>
    {(currentUv || humidity !== null) && <div className="home-weather-details">
      {currentUv && <span title={`자외선 지수 예보 ${currentUv.index}`}>
        자외선 예보 <b>{uvLabel(currentUv.index)}</b>
      </span>}
      {humidity !== null && <span title={observed}>실외 습도 <b>{humidity}%</b></span>}
    </div>}
  </div>;
}

export function WeatherLocationSetting() {
  const [status, setStatus] = useState<"ready" | "checking" | "located" | "unavailable">("ready");

  async function enableLocation() {
    setStatus("checking");
    const location = await locateWeatherRegion(true);
    setStatus(location.status === "located" ? "located" : "unavailable");
  }

  return <details>
    <summary>홈 날씨 위치 설정</summary>
    <p>현재 위치를 허용하면 홈에 가까운 지역의 날씨를 표시해요.</p>
    <button type="button" onClick={() => void enableLocation()} disabled={status === "checking"}>
      {status === "checking" ? "위치 확인 중…" : "현재 위치 사용"}
    </button>
    {status === "located" && <p role="status">홈에 주변 지역 날씨를 표시해요.</p>}
    {status === "unavailable" && <p role="status">위치를 확인하지 못했어요. 홈에는 기본 지역 날씨를 표시해요.</p>}
  </details>;
}
