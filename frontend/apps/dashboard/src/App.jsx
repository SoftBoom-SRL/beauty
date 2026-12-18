import { useEffect, useState } from 'react';
import { LangProvider, staffAuth } from '@youty/shared';
import LoginPage from './LoginPage.jsx';
import { DashboardProvider } from './ctx.jsx';
import Shell from './shell/Shell.jsx';
import { dashboardKey } from './app/locationAccess.js';

export default function App() {
  const [session, setSession] = useState(staffAuth.getSession());
  useEffect(() => staffAuth.subscribe(setSession), []);

  return (
    <LangProvider>
      {session
        /* persona e salone: un cambio di salone in un'altra scheda fa ripartire
         * anche questa sul salone nuovo (vedi dashboardKey) */
        ? <DashboardProvider key={dashboardKey(session)}><Shell /></DashboardProvider>
        : <LoginPage />}
    </LangProvider>
  );
}
