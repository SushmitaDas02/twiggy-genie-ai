import { Navigate, useLocation } from "react-router-dom";

import { InlineLoader } from "./LoadingSkeleton";
import { useAuth } from "../contexts/AuthContext";

export function ProtectedRoute({ children }) {
  const { isAuthenticated, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div className="page-wrap flex min-h-[50vh] items-center justify-center">
        <InlineLoader label="Checking your session" />
      </div>
    );
  }
  if (!isAuthenticated) {
    return <Navigate replace state={{ from: location }} to="/login" />;
  }
  return children;
}
