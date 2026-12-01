/** Existing app permission only. Exact coordinates never leave this function's caller. */
export function nearestWeatherRegion(stations, {latitude, longitude, accuracy}) {
  if (![latitude, longitude, accuracy].every(Number.isFinite) || accuracy < 0 || accuracy > 25000
      || Math.abs(latitude)>90 || Math.abs(longitude)>180) return undefined;
  const radians = Math.PI / 180;
  let nearest, limit = 60;
  for (const [region, station] of Object.entries(stations)) {
    const north=(latitude-station.lat)*radians;
    const east=(longitude-station.lon)*radians*Math.cos((latitude+station.lat)*radians/2);
    const distance=6371*Math.hypot(north,east);
    if(distance<limit){nearest=region;limit=distance;}
  }
  return nearest;
}

export async function currentWeatherRegion({navigator=globalThis.navigator, fetcher=globalThis.fetch,
                                            now=Date.now, timeoutMs=2500}={}) {
  // Do not prompt, select a default city, call an IP locator or persist GPS.
  if(!navigator?.permissions?.query || !navigator?.geolocation) return undefined;
  let timer, active=true;
  const controller=new AbortController();
  const lookup=async()=>{
    if((await navigator.permissions.query({name:'geolocation'})).state!=='granted'||!active)return undefined;
    const stations=await fetcher(new URL('./weather-regions.json',import.meta.url),
                                {signal:controller.signal}).then(r=>r.ok?r.json():null);
    if(!stations||!active)return undefined;
    return new Promise(resolve=>navigator.geolocation.getCurrentPosition(position=>{
      if(!active||!position?.coords){resolve(undefined);return;}
      const age=now()-position.timestamp;
      resolve(Number.isFinite(age)&&age>=0&&age<=600000?nearestWeatherRegion(stations,position.coords):undefined);
    },()=>resolve(undefined),{enableHighAccuracy:false,maximumAge:600000,timeout:timeoutMs}));
  };
  try{return await Promise.race([lookup(),new Promise(resolve=>{timer=setTimeout(()=>resolve(undefined),timeoutMs);})]);}
  catch{return undefined;}
  finally{active=false;controller.abort();clearTimeout(timer);}
}
