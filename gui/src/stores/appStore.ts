import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type {
  HardwareInfo,
  Issue,
  Profile,
  Backup,
  BackendStateVerification,
  GuiConfigSummary,
  Page,
  Theme,
} from '@/lib/types';
import * as api from '@/lib/api';

interface AppState {
  // Hydration state
  _hasHydrated: boolean;
  setHasHydrated: (state: boolean) => void;
  // Navigation
  currentPage: Page;
  setPage: (page: Page) => void;

  // Theme
  theme: Theme;
  setTheme: (theme: Theme) => void;

  // Admin status
  isAdmin: boolean;
  checkAdmin: () => Promise<void>;

  // Hardware
  hardware: HardwareInfo | null;
  hardwareLoading: boolean;
  hardwareError: string | null;
  detectHardware: () => Promise<void>;

  // Audit
  auditResults: Issue[];
  auditLoading: boolean;
  auditError: string | null;
  auditHasRun: boolean;
  runAudit: () => Promise<void>;

  // Profiles
  profiles: Profile[];
  profilesLoading: boolean;
  loadProfiles: () => Promise<void>;

  // Active profile tracking
  activeProfile: string | null;  // Profile ID of currently applied profile
  activeProfileAppliedAt: string | null;  // ISO timestamp when profile was applied
  activeProfileVerification: BackendStateVerification | null;
  activeProfileRebootPending: boolean;
  activeProfileRebootReasons: string[];
  activeProfileStateKnown: boolean;
  activeProfileStateError: string | null;
  setActiveProfileStateLoading: () => void;
  setActiveProfileStateError: (error: string) => void;
  setActiveProfile: (
    profileId: string | null,
    appliedAt?: string,
    verification?: BackendStateVerification | null,
    rebootPending?: boolean,
    rebootReasons?: string[]
  ) => void;

  // Backups
  backups: Backup[];
  backupsLoading: boolean;
  backupsError: string | null;
  loadBackups: () => Promise<void>;

  // Config & bootstrap
  configSummary: GuiConfigSummary | null;
  bootstrapped: boolean;
  bootstrapFromBackend: () => Promise<void>;

  // Settings mode
  settingsMode: 'simple' | 'advanced';
  setSettingsMode: (mode: 'simple' | 'advanced') => void;

  // Profile wizard state
  wizardProfile: string | null;
  wizardStep: number;
  setWizardProfile: (profileId: string | null) => void;
  setWizardStep: (step: number) => void;
  resetWizard: () => void;
}

export const useAppStore = create<AppState>()(
  persist(
    (set) => ({
      // Hydration state - tracks when localStorage data has been loaded
      _hasHydrated: false,
      setHasHydrated: (state) => set({ _hasHydrated: state }),

      // Navigation
      currentPage: 'home',
      setPage: (page) => set({ currentPage: page }),

      // Theme
      // The instrument defaults to its dark faceplate; light and system stay
      // one toggle away.
      theme: 'dark',
      setTheme: (theme) => {
        set({ theme });
        applyTheme(theme);
      },

      // Admin status
      isAdmin: false,
      checkAdmin: async () => {
        try {
          const isAdmin = await api.isAdmin();
          set({ isAdmin });
        } catch {
          set({ isAdmin: false });
        }
      },

      // Hardware
      hardware: null,
      hardwareLoading: false,
      hardwareError: null,
      detectHardware: async () => {
        set({ hardwareLoading: true, hardwareError: null });
        try {
          const hardware = await api.detectHardware();
          set({ hardware, hardwareLoading: false });
        } catch (error) {
          set({
            hardwareError:
              error instanceof Error ? error.message : 'Detection failed',
            hardwareLoading: false,
          });
        }
      },

      // Audit
      auditResults: [],
      auditLoading: false,
      auditError: null,
      auditHasRun: false,
      runAudit: async () => {
        set({ auditLoading: true, auditError: null });
        try {
          const results = await api.runAudit();
          set({ auditResults: results, auditLoading: false, auditHasRun: true });
        } catch (error) {
          set({
            auditError: error instanceof Error ? error.message : 'Audit failed',
            auditLoading: false,
            auditHasRun: false,
          });
        }
      },

      // Profiles
      profiles: [],
      profilesLoading: false,
      loadProfiles: async () => {
        set({ profilesLoading: true });
        try {
          const profiles = await api.getProfiles();
          set({ profiles, profilesLoading: false });
        } catch {
          set({ profilesLoading: false });
        }
      },

      // Active profile tracking
      activeProfile: null,
      activeProfileAppliedAt: null,
      activeProfileVerification: null,
      activeProfileRebootPending: false,
      activeProfileRebootReasons: [],
      activeProfileStateKnown: false,
      activeProfileStateError: null,
      setActiveProfileStateLoading: () => set({
        activeProfileVerification: null,
        activeProfileRebootPending: false,
        activeProfileRebootReasons: [],
        activeProfileStateKnown: false,
        activeProfileStateError: null,
      }),
      setActiveProfileStateError: (error) => set({
        activeProfileVerification: null,
        activeProfileRebootPending: false,
        activeProfileRebootReasons: [],
        activeProfileStateKnown: true,
        activeProfileStateError: error,
      }),
      setActiveProfile: (
        profileId,
        appliedAt,
        verification,
        rebootPending = false,
        rebootReasons = []
      ) => set({
        activeProfile: profileId,
        activeProfileAppliedAt: profileId ? (appliedAt || new Date().toISOString()) : null,
        activeProfileVerification: profileId ? (verification ?? null) : null,
        activeProfileRebootPending: profileId ? rebootPending : false,
        activeProfileRebootReasons: profileId ? rebootReasons : [],
        activeProfileStateKnown: true,
        activeProfileStateError: null,
      }),

      // Backups
      backups: [],
      backupsLoading: false,
      backupsError: null as string | null,
      loadBackups: async () => {
        set({ backupsLoading: true, backupsError: null });
        try {
          const backups = await api.getBackups();
          set({ backups, backupsLoading: false });
        } catch (error) {
          console.error('Failed to load backups:', error);
          set({
            backupsLoading: false,
            backupsError: error instanceof Error ? error.message : 'Failed to load backups'
          });
        }
      },

      // Config & bootstrap
      configSummary: null,
      bootstrapped: false,
      bootstrapFromBackend: async () => {
        set({
          profilesLoading: true,
          backupsLoading: true,
          hardwareLoading: true,
          backupsError: null,
          hardwareError: null,
        });
        try {
          const payload = await api.getGuiInit(true);
          const state = payload.state;
          set({
            isAdmin: payload.is_admin,
            profiles: payload.profiles,
            profilesLoading: false,
            backups: payload.backups,
            backupsLoading: false,
            hardware: payload.hardware,
            hardwareLoading: false,
            configSummary: payload.config,
            activeProfile: state.current_profile,
            activeProfileAppliedAt: state.current_profile
              ? state.applied_at || new Date().toISOString()
              : null,
            activeProfileVerification: state.current_profile ? (state.verification ?? null) : null,
            activeProfileRebootPending: state.current_profile ? state.reboot_pending : false,
            activeProfileRebootReasons: state.current_profile ? state.reboot_reasons : [],
            activeProfileStateKnown: true,
            activeProfileStateError: null,
            bootstrapped: true,
          });
        } catch (error) {
          set({
            profilesLoading: false,
            backupsLoading: false,
            hardwareLoading: false,
            activeProfileStateKnown: true,
            activeProfileStateError:
              error instanceof Error ? error.message : 'Failed to initialize backend state',
            bootstrapped: true,
          });
        }
      },

      // Settings mode
      settingsMode: 'simple',
      setSettingsMode: (mode) => set({ settingsMode: mode }),

      // Profile wizard
      wizardProfile: null,
      wizardStep: 0,
      setWizardProfile: (profileId) => set({ wizardProfile: profileId }),
      setWizardStep: (step) => set({ wizardStep: step }),
      resetWizard: () => set({ wizardProfile: null, wizardStep: 0 }),
    }),
    {
      name: 'abso-storage',
      partialize: (state) => ({
        theme: state.theme,
        settingsMode: state.settingsMode,
      }),
      merge: (persistedState, currentState) => {
        const persisted = persistedState as Partial<AppState> | undefined;
        return {
          ...currentState,
          theme: persisted?.theme ?? currentState.theme,
          settingsMode: persisted?.settingsMode ?? currentState.settingsMode,
        };
      },
      onRehydrateStorage: () => (state) => {
        state?.setHasHydrated(true);
      },
    }
  )
);

/**
 * Apply theme to document
 */
function applyTheme(theme: Theme) {
  const root = document.documentElement;
  root.classList.remove('light', 'dark');

  if (theme === 'system') {
    const systemDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    root.classList.add(systemDark ? 'dark' : 'light');
  } else {
    root.classList.add(theme);
  }
}

// Initialize theme on load
if (typeof window !== 'undefined') {
  const stored = localStorage.getItem('abso-storage');
  if (stored) {
    try {
      const { state } = JSON.parse(stored);
      if (state?.theme) {
        applyTheme(state.theme);
      }
    } catch {
      // Ignore parse errors
    }
  }

  // Listen for system theme changes
  window
    .matchMedia('(prefers-color-scheme: dark)')
    .addEventListener('change', () => {
      const { theme } = useAppStore.getState();
      if (theme === 'system') {
        applyTheme('system');
      }
    });
}
