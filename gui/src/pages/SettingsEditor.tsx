import { Header } from '@/components/Header';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ArrowRight, RefreshCw, ShieldAlert } from 'lucide-react';
import { useAppStore } from '@/stores/appStore';

export function SettingsEditor() {
  const {
    settingsMode,
    setSettingsMode,
    setPage,
    activeProfile,
    profiles,
    configSummary,
    bootstrapFromBackend,
  } = useAppStore();

  const activeProfileObj = activeProfile
    ? profiles.find((profile) => profile.id === activeProfile) ?? null
    : null;

  return (
    <div className="min-h-screen">
      <Header showBack title="Settings & Config" />

      <main className="container mx-auto max-w-4xl px-6 py-6 space-y-6">
        <Card className="wizard-panel border-warning/40 bg-warning/5 shadow-none">
          <CardContent className="pt-6">
            <div className="flex gap-3">
              <ShieldAlert className="h-5 w-5 text-warning flex-shrink-0 mt-0.5" />
              <div className="space-y-3">
                <div>
                  <p className="font-medium">Transactional profile pipeline</p>
                  <p className="text-sm text-muted-foreground">
                    Live system settings are applied through profiles so automatic backup,
                    preflight validation, and rollback remain atomic. Machine overrides live in{' '}
                    <code className="font-mono text-xs">abso.yaml</code> and tray preferences in the
                    PowerShell system tray.
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button onClick={() => setPage('profile-wizard')}>
                    Apply a Profile
                    <ArrowRight className="h-4 w-4 ml-2" />
                  </Button>
                  <Button variant="outline" onClick={() => setPage('audit')}>
                    Run Audit
                  </Button>
                  <Button variant="outline" onClick={() => void bootstrapFromBackend()}>
                    <RefreshCw className="h-4 w-4 mr-2" />
                    Refresh Config
                  </Button>
                </div>
              </div>
            </div>
          </CardContent>
        </Card>

        <div className="flex items-center justify-between">
          <Tabs
            value={settingsMode}
            onValueChange={(v) => setSettingsMode(v as 'simple' | 'advanced')}
          >
            <TabsList>
              <TabsTrigger value="simple">Overview</TabsTrigger>
              <TabsTrigger value="advanced">Machine Overrides</TabsTrigger>
            </TabsList>
          </Tabs>
        </div>

        <Card className="wizard-panel shadow-none">
          <CardHeader className="pb-3">
            <CardTitle className="text-lg">Active Profile Target</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            {activeProfileObj ? (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-semibold text-base">{activeProfileObj.display_name}</div>
                    <p className="text-muted-foreground">{activeProfileObj.description}</p>
                  </div>
                  <Badge variant="success">{activeProfileObj.id}</Badge>
                </div>
                <div className="grid gap-2 sm:grid-cols-2 pt-2">
                  <div className="rounded-md border border-border/60 p-3">
                    <div className="text-xs uppercase tracking-wider text-muted-foreground">
                      Optimization Target
                    </div>
                    <div className="font-mono mt-1">{activeProfileObj.optimization_target}</div>
                  </div>
                  <div className="rounded-md border border-border/60 p-3">
                    <div className="text-xs uppercase tracking-wider text-muted-foreground">
                      Sync Mode
                    </div>
                    <div className="font-mono mt-1">{activeProfileObj.sync_mode ?? 'agnostic'}</div>
                  </div>
                </div>
                {activeProfileObj.handlers && activeProfileObj.handlers.length > 0 && (
                  <div className="pt-2">
                    <div className="text-xs uppercase tracking-wider text-muted-foreground mb-2">
                      Managed Handlers ({activeProfileObj.handlers.length})
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {activeProfileObj.handlers.map((handler) => (
                        <Badge key={handler} variant="secondary">
                          {handler.replace('SettingsHandler', '')}
                        </Badge>
                      ))}
                    </div>
                  </div>
                )}
              </>
            ) : (
              <p className="text-muted-foreground">
                No active profile is currently applied. Choose a profile from the Profiles page to
                inspect its active handlers and targets.
              </p>
            )}
          </CardContent>
        </Card>

        {settingsMode === 'advanced' && (
          <Card className="wizard-panel shadow-none">
            <CardHeader className="pb-3">
              <CardTitle className="text-lg">Live Configuration (abso.yaml)</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4 text-sm">
              {configSummary ? (
                configSummary.error ? (
                  <p className="text-destructive">Failed to read config: {configSummary.error}</p>
                ) : (
                  <>
                    <div className="flex items-center justify-between gap-4">
                      <span className="text-muted-foreground">Config File</span>
                      <span className="font-mono text-xs truncate">{configSummary.config_path}</span>
                    </div>
                    <div className="flex items-center justify-between gap-4">
                      <span className="text-muted-foreground">Backup Directory</span>
                      <span className="font-mono text-xs">{configSummary.backup_dir || 'backups'}</span>
                    </div>
                    <div className="flex items-center justify-between gap-4">
                      <span className="text-muted-foreground">CPU Balancer Default</span>
                      <Badge variant={configSummary.cpu_balancer_enabled ? 'success' : 'secondary'}>
                        {configSummary.cpu_balancer_enabled ? 'Enabled' : 'Disabled'}
                      </Badge>
                    </div>
                    <div className="flex items-center justify-between gap-4">
                      <span className="text-muted-foreground">Watchdog Rules</span>
                      <span className="font-mono">{configSummary.watchdog_rule_count ?? 0}</span>
                    </div>
                    <div>
                      <div className="text-muted-foreground mb-1">Disabled Handlers</div>
                      {configSummary.disabled_handlers && configSummary.disabled_handlers.length > 0 ? (
                        <div className="flex flex-wrap gap-1.5">
                          {configSummary.disabled_handlers.map((h) => (
                            <Badge key={h} variant="warning">
                              {h}
                            </Badge>
                          ))}
                        </div>
                      ) : (
                        <span className="text-xs text-muted-foreground">None</span>
                      )}
                    </div>
                    <div>
                      <div className="text-muted-foreground mb-1">Protected Processes</div>
                      {configSummary.protected_processes &&
                      configSummary.protected_processes.length > 0 ? (
                        <div className="flex flex-wrap gap-1.5">
                          {configSummary.protected_processes.map((p) => (
                            <Badge key={p} variant="secondary">
                              {p}
                            </Badge>
                          ))}
                        </div>
                      ) : (
                        <span className="text-xs text-muted-foreground">Built-in defaults only</span>
                      )}
                    </div>
                  </>
                )
              ) : (
                <p className="text-muted-foreground">
                  Configuration has not loaded yet. Click Refresh Config above to query the backend.
                </p>
              )}
            </CardContent>
          </Card>
        )}
      </main>
    </div>
  );
}
