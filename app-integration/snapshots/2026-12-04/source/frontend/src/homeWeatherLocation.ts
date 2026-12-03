import {Capacitor, registerPlugin} from "@capacitor/core";
import regions from "../../public_site/weather-regions.json";

export type WeatherRegion = keyof typeof regions;
type LocationFix =
  | {status:"available"; latitude:number; longitude:number}
  | {status:"prompt" | "unavailable"};
type LocationResult = {status:"located"; region:WeatherRegion} | {status:"prompt" | "unavailable"};

const nativeLocation = registerPlugin<{locate(options:{allowPrompt:boolean}):Promise<LocationFix>}>("HomeWeatherLocation");
const radians = Math.PI / 180;

// Outside representative station coverage, the home screen uses its labeled default region.
export function nearestWeatherRegion(latitude:number, longitude:number):WeatherRegion | undefined {
  let nearest: WeatherRegion | undefined;
  let distanceLimit = 60; // km, maximum display distance for a representative city
  for (const key of Object.keys(regions) as WeatherRegion[]) {
    const station = regions[key];
    const north = (latitude - station.lat) * radians;
    const east = (longitude - station.lon) * radians * Math.cos((latitude + station.lat) * radians / 2);
    const distance = 6371 * Math.hypot(north, east);
    if (distance < distanceLimit) {
      nearest = key;
      distanceLimit = distance;
    }
  }
  return nearest;
}

async function browserFix(allowPrompt:boolean):Promise<LocationFix> {
  if (!navigator.geolocation) return {status:"unavailable"};
  if (!allowPrompt) {
    const permission = await navigator.permissions?.query({name:"geolocation"}).catch(()=>undefined);
    if (permission?.state === "denied") return {status:"unavailable"};
    if (permission?.state !== "granted") return {status:"prompt"};
  }
  return new Promise(resolve => navigator.geolocation.getCurrentPosition(
    ({coords}) => resolve(!Number.isFinite(coords.accuracy) || coords.accuracy < 0 || coords.accuracy > 25_000 ? {status:"unavailable"} :
      {status:"available", latitude:coords.latitude, longitude:coords.longitude}),
    () => resolve({status:"unavailable"}),
    {enableHighAccuracy:false, maximumAge:600_000, timeout:8000}
  ));
}

export async function locateWeatherRegion(allowPrompt:boolean):Promise<LocationResult> {
  try {
    const fix = Capacitor.getPlatform() === "ios"
      ? await nativeLocation.locate({allowPrompt})
      : await browserFix(allowPrompt);
    if (fix.status !== "available") return {status:fix.status};
    const region = nearestWeatherRegion(fix.latitude, fix.longitude);
    return region ? {status:"located", region} : {status:"unavailable"};
  } catch {
    return {status:"unavailable"};
  }
}
