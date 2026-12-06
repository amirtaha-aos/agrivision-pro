import { useEffect, useState } from 'react';

export default function CloudSession() {
  const [user, setUser] = useState(null);
  useEffect(() => {
    if (process.env.REACT_APP_SAME_ORIGIN !== '1') return;
    const controller = new AbortController();
    let timer;
    async function refresh() {
      try {
        const result = await fetch('/auth/me', { signal: controller.signal, cache: 'no-store' });
        if (result.status === 401) { window.location.assign('/login'); return; }
        if (!result.ok) throw new Error('Session status unavailable');
        setUser(await result.json());
      } catch (error) {
        if (error.name !== 'AbortError') setUser(null);
      }
      if (!controller.signal.aborted) timer = setTimeout(refresh, 60000);
    }
    refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, []);
  if (!user) return null;
  return <div className="flex justify-end items-center gap-3 px-4 py-2 text-sm border-b border-emerald-500/20">
    <span>{user.name}</span>
    <form method="post" action="/auth/logout"><button className="rounded-lg border border-current px-3 py-1" type="submit">Sign out</button></form>
  </div>;
}
