import { Toaster } from "@/components/ui/toaster";
import { Toaster as Sonner } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Routes, Route } from "react-router-dom";
import Catalog from "@/features/catalog/Catalog";
import Login from "@/features/auth/Login";
import Dashboard from "@/features/dashboard/Dashboard";
import LoanApplications from "@/features/applications/LoanApplications";
import LoanDisbursement from "@/features/disbursements/LoanDisbursement";
import EMITracking from "@/features/repayments/EMITracking";
import Documents from "@/features/verification/Documents";
import Notifications from "./pages/Notifications";
import Customers from "./pages/Customers";
import Reports from "@/features/reports/Reports";
import AdminProfile from "./pages/AdminProfile";
import Tickets from "./pages/Tickets";
import LoanDetails from "@/features/applications/LoanDetails";
import NotFound from "./pages/NotFound";

const queryClient = new QueryClient();

const App = () => (
  <QueryClientProvider client={queryClient}>
    <TooltipProvider>
      <Toaster />
      <Sonner />
      <BrowserRouter basename={import.meta.env.BASE_URL}>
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
      </BrowserRouter>
    </TooltipProvider>
  </QueryClientProvider>
);

export default App;
