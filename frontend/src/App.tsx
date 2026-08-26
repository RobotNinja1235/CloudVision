import { Route, Routes } from "react-router-dom";

import { AiHomePage } from "@/pages/AiHomePage";
import { HomePage } from "@/pages/HomePage";
import { NotFoundPage } from "@/pages/NotFoundPage";

export function App() {
  return (
    <Routes>
      <Route path="/" element={<HomePage />} />
      <Route path="/ai" element={<AiHomePage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
