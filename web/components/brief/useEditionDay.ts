import { useEffect, useState } from "react";

// Refresh an open issue once at a local day boundary, including after a sleeping tab returns.
// The server still chooses the actual reporting dates and applies data lag.
export function useEditionDay(daily: boolean) {
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    if (!daily) return;
    let day = new Date().toDateString();
    const check = () => {
      const now = new Date().toDateString();
      if (day !== now && !document.hidden) {
        day = now;
        setRefresh(n => n + 1);
      }
    };
    const timer = window.setInterval(check, 60000);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [daily]);
  return refresh;
}
