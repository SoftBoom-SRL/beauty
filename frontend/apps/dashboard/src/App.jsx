import { useEffect, useState } from 'react';
import { LangProvider, staffAuth } from '@youty/shared';
import LoginPage from './LoginPage.jsx';
import NoRolePage from './NoRolePage.jsx';
import { DashboardProvider } from './ctx.jsx';
import Shell from './shell/Shell.jsx';
import { dashboardKey } from './app/locationAccess.js';

export default function App() {
  const [session, setSession] = useState(staffAuth.getSession());
  useEffect(() => staffAuth.subscribe(setSession), []);

  return (
    <LangProvider>
      {!session ? <LoginPage />
        : session.needs_role ? <NoRolePage key={dashboardKey(session)} session={session} />
          /* persona e salone: un cambio di salone in un'altra scheda fa ripartire
           * anche questa sul salone nuovo (vedi dashboardKey) */
          : <DashboardProvider key={dashboardKey(session)}><Shell /></DashboardProvider>}
    </LangProvider>
  );
}
