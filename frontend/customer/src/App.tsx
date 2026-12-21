import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Routes, Route, useLocation } from "react-router-dom";
import Index from "./pages/Index";
import NotFound from "./pages/NotFound";
import Login from "@/features/auth/Login";
import Signup from "@/features/auth/Signup";
import Dashboard from "@/features/dashboard/Dashboard";
import { AIChatbot } from "@/features/chatbot/AIChatbot";

import { Toaster } from "./components/ui/toaster";

import Finder from "@/features/loans/Finder";
import Estimate from "@/features/loans/Estimate";

function SiteChat() {
  const {pathname} = useLocation();
  return ["/estimate", "/schemes"].includes(pathname.replace(/\/+$/, "")) ? null : <AIChatbot />;
}

const queryClient = new QueryClient();

const App = () => (
  <QueryClientProvider client={queryClient}>
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Index />} />
        <Route path="/schemes" element={<Finder />} />
        <Route path="/estimate" element={<Estimate />} />
        <Route path="/login" element={<Login />} />
        <Route path="/signup" element={<Signup />} />
        <Route path="/dashboard" element={<Dashboard />} />
        {/* ADD ALL CUSTOM ROUTES ABOVE THE CATCH-ALL "*" ROUTE */}
        <Route path="*" element={<NotFound />} />
      </Routes>
      <SiteChat />
      <Toaster />
    </BrowserRouter>
  </QueryClientProvider>
);

export default App;
