import { lazy, Suspense } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Routes, Route } from "react-router-dom";
import Index from "./pages/Index";
import NotFound from "./pages/NotFound";
import Login from "@/features/auth/Login";
import PasswordRecovery from "@/features/auth/PasswordRecovery";
const Signup = lazy(() => import("@/features/auth/Signup"));
const Dashboard = lazy(() => import("@/features/dashboard/Dashboard"));
import { AIChatbot } from "@/features/chatbot/AIChatbot";

import { Toaster } from "./components/ui/toaster";

const Participant = lazy(() => import("./pages/Participant"));
const Finder = lazy(() => import("@/features/loans/Finder"));
const Estimate = lazy(() => import("@/features/loans/Estimate"));

function SiteChat() {
  return <AIChatbot />;
}

const queryClient = new QueryClient();

const App = () => (
  <QueryClientProvider client={queryClient}>
    <BrowserRouter>
      <Suspense fallback={<div role="status" className="p-6">Loading…</div>}>
      <Routes>
        <Route path="/participant" element={<Participant />} />
        <Route path="/" element={<Index />} />
        <Route path="/schemes" element={<Finder />} />
        <Route path="/estimate" element={<Estimate />} />
        <Route path="/login" element={<Login />} />
        <Route path="/forgot-password" element={<PasswordRecovery />} />
        <Route path="/reset-password" element={<PasswordRecovery />} />
        <Route path="/signup" element={<Signup />} />
        <Route path="/dashboard" element={<Dashboard />} />
        {/* ADD ALL CUSTOM ROUTES ABOVE THE CATCH-ALL "*" ROUTE */}
        <Route path="*" element={<NotFound />} />
      </Routes>
      </Suspense>
      <SiteChat />
      <Toaster />
    </BrowserRouter>
  </QueryClientProvider>
);

export default App;
