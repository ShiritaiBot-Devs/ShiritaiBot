import { NoticeProvider } from "./hooks/useNotice";
import { DesktopTitleBar } from "./components/DesktopTitleBar";
import { AuthProvider } from "./providers/AuthProvider";
import { RealtimeProvider } from "./providers/RealtimeProvider";
import {
  ThemeProvider,
  useWorkspaceAppearance,
} from "./providers/ThemeProvider";
import { ConfigDraftProvider } from "./providers/ConfigDraftProvider";
import { lazy, Suspense } from "react";
import { OnboardingProvider } from "./features/onboarding/OnboardingProvider";
import { LoadingBar } from "./components/LoadingBar";
import { useTranslation } from "react-i18next";

const WorkspaceShell = lazy(async () => ({
  default: (await import("./shell/WorkspaceShell")).WorkspaceShell,
}));
const IsolatedAppearance = lazy(async () => ({
  default: (await import("./features/settings/AppearanceSettings"))
    .AppearanceSettings,
}));

function WorkspaceEntry() {
  const { prefs } = useWorkspaceAppearance();
  const { t } = useTranslation("shell");
  const loading = <LoadingBar label={t("config.loading")} />;
  if (!prefs) return loading;
  return (
    <Suspense fallback={loading}>
      <ConfigDraftProvider>
        <RealtimeProvider>
          <OnboardingProvider>
            <WorkspaceShell />
          </OnboardingProvider>
        </RealtimeProvider>
      </ConfigDraftProvider>
    </Suspense>
  );
}

export function App() {
  // Separate browser origin, static assets only. Never bootstrap a WebUI session here.
  if (location.origin === "https://appearance.shiritai.invalid")
    return (
      <NoticeProvider>
        <ThemeProvider>
          <main style={{ maxWidth: 780, margin: "32px auto" }}>
            <Suspense fallback={null}>
              <IsolatedAppearance />
            </Suspense>
          </main>
        </ThemeProvider>
      </NoticeProvider>
    );
  return (
    <NoticeProvider>
      <DesktopTitleBar />
      <AuthProvider>
        <ThemeProvider>
          <WorkspaceEntry />
        </ThemeProvider>
      </AuthProvider>
    </NoticeProvider>
  );
}
