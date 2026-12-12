import { Navigate } from "react-router-dom";

export default function AccountsPage() {
  return <Navigate to="/settings?tab=accounts" replace />;
}
