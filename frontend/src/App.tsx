import { Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import Conversations from "./pages/Conversations";
import Dashboard from "./pages/Dashboard";
import Debug from "./pages/Debug";
import Escalations from "./pages/Escalations";
import Knowledge from "./pages/Knowledge";
import Settings from "./pages/Settings";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="knowledge" element={<Knowledge />} />
        <Route path="conversations" element={<Conversations />} />
        <Route path="escalations" element={<Escalations />} />
        <Route path="debug" element={<Debug />} />
        <Route path="settings" element={<Settings />} />
      </Route>
    </Routes>
  );
}
