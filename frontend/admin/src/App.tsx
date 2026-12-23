import { lazy, Suspense } from "react";
import { Toaster } from "@/components/ui/toaster";
import { Toaster as Sonner } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Routes, Route } from "react-router-dom";
const Catalog = lazy(() => import("@/features/catalog/Catalog"));
import Login from "@/features/auth/Login";
const Dashboard = lazy(() => import("@/features/dashboard/Dashboard"));
const LoanApplications = lazy(() => import("@/features/applications/LoanApplications"));
const LoanDisbursement = lazy(() => import("@/features/disbursements/LoanDisbursement"));
const EMITracking = lazy(() => import("@/features/repayments/EMITracking"));
const Documents = lazy(() => import("@/features/verification/Documents"));
const Notifications = lazy(() => import("./pages/Notifications"));
const Customers = lazy(() => import("./pages/Customers"));
const Reports = lazy(() => import("@/features/reports/Reports"));
const AdminProfile = lazy(() => import("./pages/AdminProfile"));
const Tickets = lazy(() => import("./pages/Tickets"));
const LoanDetails = lazy(() => import("@/features/applications/LoanDetails"));
import NotFound from "./pages/NotFound";

const queryClient = new QueryClient();

const App = () => (
  <QueryClientProvider client={queryClient}>
    <TooltipProvider>
      <Toaster />
      <Sonner />
      <BrowserRouter basename={import.meta.env.BASE_URL}>
        <Suspense fallback={<div role="status" className="p-6">Loading…</div>}>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/" element={<Dashboard />} />
          <Route path="/catalog" element={<Catalog />} />
          <Route path="/loans" element={<LoanApplications />} />
          <Route path="/loans/:id" element={<LoanDetails />} />
          <Route path="/disbursement" element={<LoanDisbursement />} />
          <Route path="/emi" element={<EMITracking />} />
          <Route path="/documents" element={<Documents />} />
          <Route path="/notifications" element={<Notifications />} />
          <Route path="/customers" element={<Customers />} />
          <Route path="/reports" element={<Reports />} />
          <Route path="/profile" element={<AdminProfile />} />
          <Route path="/tickets" element={<Tickets />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
        </Suspense>
      </BrowserRouter>
    </TooltipProvider>
  </QueryClientProvider>
);

export default App;
