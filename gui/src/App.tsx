import { useEffect, useRef } from 'react';
import { useAppStore } from '@/stores/appStore';
import { StatusBar } from '@/components/StatusBar';
import {
  Home,
  ProfileWizard,
  SettingsEditor,
  AuditDetails,
  BackupManager,
  Reports,
  TimerResolution,
} from '@/pages';

function App() {
  const { currentPage, _hasHydrated, bootstrapFromBackend } = useAppStore();
  const bootstrapStarted = useRef(false);

  useEffect(() => {
    if (!_hasHydrated || bootstrapStarted.current) {
      return;
    }
    bootstrapStarted.current = true;
    void bootstrapFromBackend();
  }, [_hasHydrated, bootstrapFromBackend]);

  // Wait for hydration to prevent flash of default state
  if (!_hasHydrated) {
    return null;
  }

  const renderPage = () => {
    switch (currentPage) {
      case 'home':
        return <Home />;
      case 'profile-wizard':
        return <ProfileWizard />;
      case 'settings':
        return <SettingsEditor />;
      case 'audit':
        return <AuditDetails />;
      case 'backups':
        return <BackupManager />;
      case 'reports':
        return <Reports />;
      case 'timer':
        return <TimerResolution />;
      default:
        return <Home />;
    }
  };

  return (
    <div className="app-shell">
      {renderPage()}
      <StatusBar />
      <div className="app-grain" aria-hidden="true" />
    </div>
  );
}

export default App;
