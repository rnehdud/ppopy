import {act,fireEvent,render,screen,waitFor,within} from "@testing-library/react";
import MirayWorkspace from "./MirayWorkspace";
import HomeWeather, {WeatherLocationSetting} from "./HomeWeather";
import {nearestWeatherRegion} from "./homeWeatherLocation";
import type {MirayPortfolio} from "./mirayPortfolio";
import {readWeather,onRequestGet} from "../../public_site/functions/api/weather/[region]";

const op="sha256:"+"a".repeat(64);
const product={id:"p",name:"합성 로션",brand:"",option:"",category:"moisturizer" as const,evidence_status:"review_required" as const,match_source:"catalog" as const,frequency:"unknown",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null};
const portfolio:MirayPortfolio={version:"1.3.0",products:[product],periods:{am:["p"],pm:[]},morning_water_only:true,weekly_plans:{p:{mode:"daily",am:[1,2,3,4,5,6,7],pm:[]}}};
const store={read:vi.fn(async()=>({portfolio,revision:1})),save:vi.fn()};
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks();localStorage.clear();});

it("shows the authorized routine while weather and history are pending and reads just the tapped saved result",async()=>{
  mockDeviceLocation("granted",33.50,126.53);
  let completeWeather!: (response:Response)=>void;
  const weatherFetch=vi.fn(()=>new Promise<Response>(resolve=>{completeWeather=resolve;}));
  vi.stubGlobal("fetch",weatherFetch);
  let visible!:()=>void;
  vi.stubGlobal("IntersectionObserver",class{constructor(cb:(e:unknown[])=>void){visible=()=>cb([{isIntersecting:true}]);}observe(){} disconnect(){}});
  const latestSummary=vi.fn(async()=>({records:[{operation_ref:op,collected_at:"2026-11-19",summary:{result:"저장한 합성 안내",concern:"",routine:""}}]}));
  const client=Object.assign(vi.fn(async()=>{throw Error("test read")}),{latestSummary});
  const tree=render(<MirayWorkspace settings={null} portfolioStore={store} memberKbClient={client} sensitiveConsentVerified historyStorageConsented/>);
  fireEvent.click(await screen.findByRole("tab",{name:"아침"}));
  expect(within(screen.getByRole("list",{name:"사용 순서"})).getAllByRole("listitem").map(item=>item.textContent))
    .toEqual(["물세안","합성 로션"]);
  expect(screen.queryByRole("group",{name:"날씨 요약"})).toBeNull();
  expect(latestSummary).not.toHaveBeenCalled();expect(client).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("tab",{name:"저녁"}));expect(screen.getByText("이 시간에 예정된 제품이 없어요.")).toBeVisible();
  expect(weatherFetch).toHaveBeenCalledTimes(1);
  await act(async()=>completeWeather(new Response(null,{status:503})));
  expect(screen.getByText("이 시간에 예정된 제품이 없어요.")).toBeVisible();
  await act(async()=>visible());expect(await screen.findByText("저장한 합성 안내")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"지난 점검 다시 보기"}));
  await waitFor(()=>expect(client).toHaveBeenCalledWith("read",{command:"read",operation_ref:op},expect.anything()));
  expect(store.read).toHaveBeenCalledTimes(1);expect(store.save).not.toHaveBeenCalled();
  tree.rerender(<MirayWorkspace settings={null} portfolioStore={store} memberKbClient={client}/>);
  expect(screen.queryByText("저장한 합성 안내")).toBeNull();
});

function mockDeviceLocation(permission: PermissionState, lat=37.57, lon=126.98) {
  const withLocation = Object.create(navigator);
  Object.defineProperties(withLocation, {
    permissions: {value:{query: async () => ({state:permission})}},
    geolocation: {value:{getCurrentPosition: vi.fn((success) => success({coords:{latitude:lat,longitude:lon,accuracy:500}}))}}
  });
  return vi.spyOn(window, "navigator", "get").mockReturnValue(withLocation);
}

it("shows nearby temperature, conditions, UV and humidity without an extra tap",async()=>{
  mockDeviceLocation("granted",35.18,129.08);
  const now=Date.parse("2026-11-21T10:15:00+09:00");
  vi.spyOn(Date,"now").mockReturnValue(now);
  const fetcher=vi.fn(async()=>Response.json({region:"busan",observedAt:now,temperature:0,humidity:57,windSpeed:0,
    condition:{label:"눈",forecastAt:null},uv:[
      {time:Date.parse("2026-11-21T09:00:00+09:00"),index:3},
      {time:Date.parse("2026-11-21T12:00:00+09:00"),index:6},
    ]}));
  vi.stubGlobal("fetch",fetcher);
  const tree=render(<HomeWeather/>);
  expect(await screen.findByText("부산 기준")).toBeVisible();
  expect(screen.getByText("57%")).toBeVisible();
  expect(screen.getByText("0°C")).toBeVisible();
  expect(screen.queryByText(/m\/s|기상청/)).toBeNull();
  expect(screen.getByText("눈")).toBeVisible();
  expect(screen.getByTitle("자외선 지수 예보 3")).toHaveTextContent(/^자외선 예보 보통$/);
  expect(screen.queryByText("높음")).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
  tree.unmount();render(<HomeWeather/>);
  expect(await screen.findByText("부산 기준")).toBeVisible();
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(fetcher).toHaveBeenCalledWith("/api/weather/busan",expect.objectContaining({credentials:"omit"}));
});

it("hides only UV at the end of the final daytime window without another request", async () => {
  mockDeviceLocation("granted",35.87,128.60);
  vi.useFakeTimers();
  try {
    const forecast = (time: string, index: number) => ({time:Date.parse(time),index});
    const now = Date.parse("2026-11-21T17:59:59.900+09:00");
    vi.setSystemTime(now);
    const fetcher = vi.fn(async () => Response.json({region:"daegu",observedAt:now,temperature:9,humidity:50,
      condition:{label:"맑음",forecastAt:null},uv:[
        forecast("2026-11-21T15:00:00+09:00",2),
        forecast("2026-11-21T18:00:00+09:00",0),
        forecast("2026-11-22T06:00:00+09:00",0),
      ]}));
    vi.stubGlobal("fetch",fetcher);
    render(<HomeWeather/>);
    await act(async()=>{ await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByTitle("자외선 지수 예보 2")).toHaveTextContent(/^자외선 예보 낮음$/);
    await act(async()=>{ await vi.advanceTimersByTimeAsync(100); });
    expect(screen.queryByText("자외선 예보")).toBeNull();
    for (const label of ["9°C", "맑음", "50%", "대구 기준"]) expect(screen.getByText(label)).toBeVisible();
    expect(fetcher).toHaveBeenCalledTimes(1);
  } finally {
    vi.useRealTimers();
  }
});

it("defaults to labeled Seoul weather without prompting when access is undecided, denied or out of range",async()=>{
  const fetcher=vi.fn(async()=>Response.json({region:"seoul",observedAt:Date.now(),humidity:45,uv:[]}));
  vi.stubGlobal("fetch",fetcher);
  for (const permission of ["prompt","denied","granted"] as const) {
    const device = mockDeviceLocation(permission,48.86,2.35);
    const tree=render(<HomeWeather/>);
    expect(await screen.findByText("서울 기준")).toBeVisible();
    expect(screen.getByText("45%")).toBeVisible();
    if (permission!=="granted") expect(navigator.geolocation.getCurrentPosition).not.toHaveBeenCalled();
    tree.unmount();
    device.mockRestore();
  }
  expect(fetcher).toHaveBeenCalledExactlyOnceWith("/api/weather/seoul",expect.objectContaining({credentials:"omit"}));
  expect(nearestWeatherRegion(48.86,2.35)).toBeUndefined();
  expect(nearestWeatherRegion(33.50,126.53)).toBe("jeju");
});

it("asks for location only when requested in the settings control",async()=>{
  mockDeviceLocation("prompt",35.18,129.08);
  render(<WeatherLocationSetting/>);
  fireEvent.click(screen.getByText("홈 날씨 위치 설정"));
  expect(screen.queryByText(/날씨 데이터 출처|기상청/)).toBeNull();
  expect(navigator.geolocation.getCurrentPosition).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"현재 위치 사용"}));
  expect(await screen.findByText("홈에 주변 지역 날씨를 표시해요.")).toBeVisible();
  expect(navigator.geolocation.getCurrentPosition).toHaveBeenCalledTimes(1);
});

it("includes cleansing in the same ordered list and substitutes water only in the morning", async()=>{
  const cleanser = {...product,id:"c",name:"합성 클렌저",category:"cleanser" as const};
  const sunscreen = {...product,id:"s",name:"합성 선크림",category:"sunscreen" as const};
  const day = {mode:"daily" as const, am:[1,2,3,4,5,6,7], pm:[1,2,3,4,5,6,7]};
  const groupedPortfolio: MirayPortfolio = {
    ...portfolio,products:[cleanser,product,sunscreen],periods:{am:["c","p","s"],pm:["c","s","p"]},
    weekly_plans:{c:day,p:day,s:day}
  };
  render(<MirayWorkspace settings={null} portfolioStore={{...store,read:async()=>({portfolio:groupedPortfolio,revision:1})}}/>);
  fireEvent.click(await screen.findByRole("tab",{name:"아침"}));
  const steps = () => within(screen.getByRole("list",{name:"사용 순서"})).getAllByRole("listitem").map(item=>item.textContent);
  expect(steps()).toEqual(["물세안","합성 로션","합성 선크림"]);
  expect(screen.queryByText("합성 클렌저")).toBeNull();
  fireEvent.click(screen.getByRole("tab",{name:"저녁"}));
  expect(steps()).toEqual(["합성 클렌저","합성 선크림","합성 로션"]);
});

it("shows classified and unclassified products in one ordered home routine", async () => {
  const ampoule = {...product,id:"a",name:"합성 앰플",category:null};
  const sunscreen = {...product,id:"s",name:"직접 등록한 합성 선크림",category:null,match_source:"manual" as const};
  const extra = {...product,id:"extra",name:"루틴에 넣지 않은 제품"};
  const everyDay = [1,2,3,4,5,6,7];
  const daily = {mode:"daily" as const,am:everyDay,pm:everyDay};
  const mixed: MirayPortfolio = {
    ...portfolio, morning_water_only:false, products:[product,sunscreen,ampoule,extra],
    periods:{am:["a","p","s"],pm:["a","p"]},
    weekly_plans:{a:daily,p:daily,s:{...daily,pm:[]}},
  };
  render(<MirayWorkspace settings={null} portfolioStore={{...store,read:async()=>({portfolio:mixed,revision:1})}}/>);
  fireEvent.click(await screen.findByRole("tab",{name:"아침"}));
  const panel = within(screen.getByRole("tabpanel"));
  const steps = () => within(panel.getByRole("list",{name:"사용 순서"})).getAllByRole("listitem").map(item=>item.textContent);
  expect(steps()).toEqual(["합성 앰플","합성 로션","직접 등록한 합성 선크림"]);
  expect(panel.getAllByRole("list")).toHaveLength(1);
  expect(panel.queryByRole("heading",{name:"등록한 제품"})).toBeNull();
  expect(panel.queryByText(extra.name)).toBeNull();
  fireEvent.click(screen.getByRole("tab",{name:"저녁"}));
  expect(steps()).toEqual(["합성 앰플","합성 로션"]);
});

it("keeps matching observations and distinguishes observed rain from a sky forecast", async () => {
  const now = Date.parse("2026-11-20T10:15:00+09:00");
  const wrap = (item: unknown) => Response.json({response:{header:{resultCode:"00"},body:{items:{item}}}});
  let observedPrecipitation = 0;
  let includeForecastPrecipitation = true;
  const sky = {baseDate:"20261120",baseTime:"0930",fcstDate:"20261120",fcstTime:"1000"};
  const observation = {baseDate:"20261120",baseTime:"0900"};
  const fetcher = vi.fn(async (url: URL, init: RequestInit) => {
    expect(init.redirect).toBe("manual");
    if (url.pathname.endsWith("getUVIdxV5")) return wrap([{areaNo:"1100000000",date:"2026112006",h0:"0",h3:"3",h6:"",h9:"6",h12:"0"}]);
    if (url.pathname.endsWith("getUltraSrtFcst")) {
      expect(url.searchParams.get("base_time")).toBe("0930");
      return wrap([
        {...sky,fcstTime:"1100",category:"SKY",fcstValue:"1"},
        {...sky,category:"SKY",fcstValue:"4"},
        ...includeForecastPrecipitation ? [{...sky,category:"PTY",fcstValue:"0"}] : [],
      ]);
    }
    return wrap([
      {...observation,category:"T1H",obsrValue:"0"},
      {...observation,baseTime:"0800",category:"REH",obsrValue:"80"},
      {...observation,category:"REH",obsrValue:"45"},
      {...observation,category:"WSD",obsrValue:"3.2"},
      {...observation,category:"PTY",obsrValue:observedPrecipitation},
    ]);
  });
  vi.stubGlobal("fetch",fetcher);

  const report = await readWeather("seoul","example",now);
  expect(report).not.toHaveProperty("windSpeed");
  expect(report).toMatchObject({
    temperature:0,humidity:45,
    condition:{label:"흐림",forecastAt:Date.parse("2026-11-20T10:00:00+09:00")},
    uv:[{time:Date.parse("2026-11-20T09:00:00+09:00"),index:3},
      {time:Date.parse("2026-11-20T15:00:00+09:00"),index:6}],
  });
  sky.baseTime = "0900";
  expect((await readWeather("seoul","example",now))?.condition).toEqual(report?.condition);
  observedPrecipitation = 1;
  expect((await readWeather("seoul","example",now))?.condition).toEqual({label:"비",forecastAt:null});
  observedPrecipitation = 0;
  includeForecastPrecipitation = false;
  expect((await readWeather("seoul","example",now))?.condition).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(12);

  const ctx = {params:{region:"seoul"},env:{},request:new Request("https://example.com/api/weather/seoul"),waitUntil:vi.fn()};
  expect((await onRequestGet(ctx)).status).toBe(503);
  expect((await onRequestGet({...ctx,params:{region:"invalid"}})).status).toBe(404);
  expect(fetcher).toHaveBeenCalledTimes(12);
});

it("keeps unscheduled products separate and opens the selected period's editor in one tap", async () => {
  const unplanned: MirayPortfolio = {
    ...portfolio, morning_water_only:false,
    weekly_plans:{p:{mode:"unset",am:[],pm:[]}}
  };
  render(<MirayWorkspace settings={null} portfolioStore={{...store,read:async()=>({portfolio:unplanned,revision:1})}}/>);
  fireEvent.click(await screen.findByRole("tab",{name:"아침"}));
  expect(within(screen.getByRole("group",{name:"사용 일정을 정하지 않은 제품"})).getByRole("button",{name:"합성 로션 사용 일정 정하기"})).toBeVisible();
  expect(within(screen.getByRole("tabpanel")).queryByRole("listitem")).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"루틴 수정"}));
  expect(screen.getByRole("region",{name:"보유 화장품에서 루틴 선택"})).toBeVisible();
});

it("switches the displayed day at Korean midnight without a new portfolio read", async () => {
  vi.useFakeTimers();
  try {
    vi.setSystemTime(new Date("2026-11-20T23:59:59.900+09:00"));
    const read=vi.fn(async()=>({portfolio,revision:1}));
    render(<MirayWorkspace settings={null} portfolioStore={{...store,read}}/>);
    await act(async()=>{});
    expect(screen.getByText("11월 20일 금요일")).toBeVisible();
    await act(async()=>{await vi.advanceTimersByTimeAsync(101);});
    expect(screen.getByText("11월 21일 토요일")).toBeVisible();
    expect(read).toHaveBeenCalledTimes(1);
  } finally { vi.useRealTimers(); }
});


it("selects the routine for Korean time on home entry, foreground return and the day boundary", async () => {
  vi.useFakeTimers();
  try {
    vi.setSystemTime(new Date("2026-11-20T14:59:59.900+09:00"));
    render(<MirayWorkspace settings={null} portfolioStore={{...store,read:async()=>({portfolio,revision:1})}}/>);
    await act(async()=>{});
    expect(screen.getByRole("tab",{name:"아침"})).toHaveAttribute("aria-selected","true");
    fireEvent.click(screen.getByRole("tab",{name:"저녁"}));
    expect(screen.getByRole("tab",{name:"저녁"})).toHaveAttribute("aria-selected","true");
    await act(async()=>{await vi.advanceTimersByTimeAsync(101);});
    expect(screen.getByRole("tab",{name:"저녁"})).toHaveAttribute("aria-selected","true");
    fireEvent.click(screen.getByRole("tab",{name:"아침"}));
    expect(screen.getByRole("tab",{name:"아침"})).toHaveAttribute("aria-selected","true");
    fireEvent(document,new Event("visibilitychange"));
    expect(screen.getByRole("tab",{name:"저녁"})).toHaveAttribute("aria-selected","true");
    await act(async()=>{await vi.advanceTimersByTimeAsync(9*60*60_000);});
    expect(screen.getByRole("tab",{name:"아침"})).toHaveAttribute("aria-selected","true");
  } finally { vi.useRealTimers(); }
});
