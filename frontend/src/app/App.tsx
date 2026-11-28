import { Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "../components/common/AppShell";
import { usePortfolioSocket } from "../hooks/usePortfolioSocket";
import { Accounts } from "../pages/Accounts";
import { Algo } from "../pages/Algo";
import { Dashboard } from "../pages/Dashboard";
import { Holdings } from "../pages/Holdings";
import { MutualFunds } from "../pages/MutualFunds";
import { Positions } from "../pages/Positions";
import { Realised } from "../pages/Realised";
import { Settings } from "../pages/Settings";

export default function App() {
  const { connected } = usePortfolioSocket();
  return (
    <AppShell liveConnected={connected}>
      <Routes>
        <Route path="/" element={<Navigate to="/dashboard" replace />} />
        <Route path="/dashboard" element={<Dashboard />} />
        <Route path="/holdings" element={<Holdings />} />
        <Route path="/mutual-funds" element={<MutualFunds />} />
        <Route path="/positions" element={<Positions />} />
        <Route path="/realised" element={<Realised />} />
        <Route path="/algo" element={<Algo />} />
        <Route path="/accounts" element={<Accounts />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>
    </AppShell>
  );
}
