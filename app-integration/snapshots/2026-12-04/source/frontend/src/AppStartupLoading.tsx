import "./appStartupLoading.css";
export default function AppStartupLoading() {
  return <main className="poppy-startup" role="status" aria-label="뽀피 시작 중" aria-busy="true">
    <div className="poppy-startup-wordmark" aria-hidden="true">뽀피</div>
    <div className="poppy-startup-progress" aria-hidden="true"><span/></div>
  </main>;
}
