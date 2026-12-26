import { BrowserRouter, Link, Navigate, Outlet, Route, Routes } from "react-router-dom";

import { AppShell } from "./components/AppShell";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { InlineLoader } from "./components/LoadingSkeleton";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { CartProvider } from "./contexts/CartContext";
import { GenieProvider } from "./contexts/GenieContext";
import { ToastProvider } from "./contexts/ToastContext";
import { LoginPage, SignupPage } from "./pages/AuthPages";
import { CartPage } from "./pages/CartPage";
import { GeniePage } from "./pages/GeniePage";
import { HomePage } from "./pages/HomePage";
import { OrderDetailPage, OrdersPage } from "./pages/OrdersPage";
import { ProfilePage } from "./pages/ProfilePage";
import { RestaurantPage } from "./pages/RestaurantPage";

function AuthRoute({ children }) {
  const { isAuthenticated, loading } = useAuth();
  if (loading) {
    return <div className="page-wrap flex min-h-screen items-center justify-center"><InlineLoader label="Checking your session" /></div>;
  }
  return isAuthenticated ? <Navigate replace to="/" /> : children;
}

function NotFoundPage() {
  return (
    <div className="page-wrap flex min-h-[65vh] flex-col items-center justify-center text-center">
      <p className="eyebrow">A wrong turn</p>
      <h1 className="mt-2 text-4xl font-bold text-ink">We can’t find that page.</h1>
      <p className="mt-3 text-sm text-muted">Let’s get you back to something tasty.</p>
      <Link className="button-primary mt-6" to="/">Explore restaurants</Link>
    </div>
  );
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<AuthRoute><LoginPage /></AuthRoute>} />
      <Route path="/signup" element={<AuthRoute><SignupPage /></AuthRoute>} />
      <Route element={<AppShell />}>
        <Route index element={<HomePage />} />
        <Route path="restaurants" element={<HomePage />} />
        <Route path="restaurants/:restaurantId" element={<RestaurantPage />} />
        <Route element={<ProtectedRoute><Outlet /></ProtectedRoute>}>
          <Route path="cart" element={<CartPage />} />
          <Route path="genie" element={<GeniePage />} />
          <Route path="chat" element={<GeniePage />} />
          <Route path="orders" element={<OrdersPage />} />
          <Route path="orders/:orderId" element={<OrderDetailPage />} />
          <Route path="profile" element={<ProfilePage />} />
        </Route>
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <ErrorBoundary>
        <AuthProvider>
          <GenieProvider>
            <CartProvider>
              <ToastProvider>
                <AppRoutes />
              </ToastProvider>
            </CartProvider>
          </GenieProvider>
        </AuthProvider>
      </ErrorBoundary>
    </BrowserRouter>
  );
}
