import { useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
  ArrowUpRight,
  Bot,
  ChevronDown,
  CircleUserRound,
  LogOut,
  Menu,
  ShoppingBag,
  Sparkles,
  Utensils,
  X,
} from "lucide-react";

import { useAuth } from "../contexts/AuthContext";
import { useCart } from "../contexts/CartContext";

const MAIN_LINKS = [
  { to: "/", label: "Explore", icon: Utensils },
  { to: "/genie", label: "Genie", icon: Bot },
];

export function AppShell() {
  const { user, logout, isAuthenticated } = useAuth();
  const { cart } = useCart();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  const cartCount = cart.items.reduce((sum, item) => sum + item.quantity, 0);

  function signOut() {
    logout();
    setUserMenuOpen(false);
    setMobileOpen(false);
    navigate("/");
  }

  function closeMenus() {
    setMobileOpen(false);
    setUserMenuOpen(false);
  }

  return (
    <div className="min-h-screen bg-[#fffdfa]">
      <header className="site-header">
        <div className="site-header-inner">
          <Link aria-label="Twiggy Genie home" className="brand-lockup" onClick={closeMenus} to="/">
            <span className="brand-mark"><Sparkles aria-hidden="true" size={20} /></span>
            <span className="brand-wordmark">twiggy<span>genie</span></span>
          </Link>

          <nav aria-label="Main navigation" className="hidden items-center gap-1 md:flex">
            {MAIN_LINKS.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  className={({ isActive }) => `nav-link ${isActive && item.to !== "/" ? "nav-link-active" : ""} ${item.to === "/" && ["/", "/restaurants"].includes(location.pathname) ? "nav-link-active" : ""}`}
                  end={item.to === "/"}
                  key={item.to}
                  to={item.to}
                >
                  <Icon aria-hidden="true" size={16} /> {item.label}
                </NavLink>
              );
            })}
            {isAuthenticated && (
              <>
                <NavLink className={({ isActive }) => `nav-link ${isActive ? "nav-link-active" : ""}`} to="/orders">
                  <ShoppingBag aria-hidden="true" size={16} /> Orders
                </NavLink>
                <NavLink className={({ isActive }) => `nav-link ${isActive ? "nav-link-active" : ""}`} to="/profile">
                  <CircleUserRound aria-hidden="true" size={16} /> Profile
                </NavLink>
              </>
            )}
          </nav>

          <div className="hidden items-center gap-2 md:flex">
            <Link aria-label={`Cart${cartCount ? `, ${cartCount} items` : ""}`} className="cart-nav-link" to="/cart">
              <ShoppingBag aria-hidden="true" size={18} />
              <span>Cart</span>
              {cartCount > 0 && <span className="cart-count">{cartCount}</span>}
            </Link>
            {isAuthenticated ? (
              <div className="relative">
                <button
                  aria-expanded={userMenuOpen}
                  aria-haspopup="menu"
                  className="user-menu-button"
                  onClick={() => setUserMenuOpen((open) => !open)}
                  type="button"
                >
                  <span className="avatar">{user?.name?.slice(0, 1)?.toUpperCase() || "T"}</span>
                  <span className="max-w-28 truncate">{user?.name?.split(" ")[0] || "Account"}</span>
                  <ChevronDown size={14} />
                </button>
                {userMenuOpen && (
                  <div className="user-dropdown" role="menu">
                    <Link onClick={closeMenus} role="menuitem" to="/profile"><CircleUserRound size={15} /> My profile</Link>
                    <button onClick={signOut} role="menuitem" type="button"><LogOut size={15} /> Sign out</button>
                  </div>
                )}
              </div>
            ) : (
              <Link className="button-primary header-signin" to="/login">
                Sign in <ArrowUpRight aria-hidden="true" size={15} />
              </Link>
            )}
          </div>

          <button
            aria-expanded={mobileOpen}
            aria-label={mobileOpen ? "Close menu" : "Open menu"}
            className="mobile-menu-toggle md:hidden"
            onClick={() => setMobileOpen((open) => !open)}
            type="button"
          >
            {mobileOpen ? <X size={21} /> : <Menu size={21} />}
          </button>
        </div>

        {mobileOpen && (
          <nav aria-label="Mobile navigation" className="mobile-menu md:hidden">
            {[...MAIN_LINKS, { to: "/cart", label: `Cart${cartCount ? ` (${cartCount})` : ""}`, icon: ShoppingBag }].map((item) => {
              const Icon = item.icon;
              return (
                <NavLink key={item.to} onClick={closeMenus} to={item.to}>
                  <Icon aria-hidden="true" size={17} /> {item.label}
                </NavLink>
              );
            })}
            {isAuthenticated ? (
              <>
                <NavLink onClick={closeMenus} to="/orders"><ShoppingBag size={17} /> Orders</NavLink>
                <NavLink onClick={closeMenus} to="/profile"><CircleUserRound size={17} /> Profile</NavLink>
                <button onClick={signOut} type="button"><LogOut size={17} /> Sign out</button>
              </>
            ) : (
              <Link onClick={closeMenus} to="/login">Sign in</Link>
            )}
          </nav>
        )}
      </header>

      <main className="min-h-[calc(100vh-15rem)] pb-20 md:pb-0">
        <Outlet />
      </main>

      <footer className="site-footer">
        <div className="page-wrap flex flex-col gap-3 py-7 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-2 text-sm font-semibold text-ink">
            <span className="brand-mark brand-mark-small"><Sparkles size={14} /></span>
            Twiggy Genie
          </div>
          <p className="text-xs text-muted">Good food, your way. Menus and availability come from local restaurants.</p>
          <span className="text-xs text-muted">Made for Bengaluru</span>
        </div>
      </footer>
    </div>
  );
}
