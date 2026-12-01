import { Route, Routes } from "react-router-dom";
import { LiveProvider } from "./api/live";
import { Layout } from "./components/Layout";
import { ToastProvider } from "./components/ui";
import { AdminProvider } from "./lib/admin";
import { AnalyticsPage } from "./pages/Analytics";
import { ArchitecturePage } from "./pages/Architecture";
import { AutoscalingPage } from "./pages/Autoscaling";
import { DemoPage } from "./pages/Demo";
import { LogsPage } from "./pages/Logs";
import { OverviewPage } from "./pages/Overview";
import { TasksPage } from "./pages/Tasks";
import { WorkersPage } from "./pages/Workers";

export function App() {
  return (
    <ToastProvider>
      <AdminProvider>
        <LiveProvider>
          <Layout>
            <Routes>
              <Route path="/" element={<OverviewPage />} />
              <Route path="/architecture" element={<ArchitecturePage />} />
              <Route path="/tasks" element={<TasksPage />} />
              <Route path="/workers" element={<WorkersPage />} />
              <Route path="/autoscaling" element={<AutoscalingPage />} />
              <Route path="/analytics" element={<AnalyticsPage />} />
              <Route path="/logs" element={<LogsPage />} />
              <Route path="/demo" element={<DemoPage />} />
              <Route path="*" element={<OverviewPage />} />
            </Routes>
          </Layout>
        </LiveProvider>
      </AdminProvider>
    </ToastProvider>
  );
}
