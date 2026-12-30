import React, { lazy, Suspense, useEffect, useState } from "react";
import {
  BrowserRouter as Router,
  Routes,
  Route,
  Navigate,
  Link,
  useLocation,
} from "react-router-dom";
import AccountMenu from "./components/AccountMenu";
import MobileDialogHost from "./components/MobileDialogHost";
import QuickActionMenu from "./components/QuickActionMenu";
import api, { getDeduped } from "./lib/api";
import {
  clearTokens,
  getRefreshToken,
  hasStoredAuthSession,
} from "./lib/authSession";
import { FaBook, FaGlobe, FaPlus, FaUser } from "react-icons/fa";

function lazyWithPreload(factory) {
  const Component = lazy(factory);
  Component.preload = factory;
  return Component;
}

// Each screen is fetched only when the visitor opens its route or when preloaded.
const Auth = lazyWithPreload(() => import("./components/Auth"));
const Dashboard = lazyWithPreload(() => import("./components/Dashboard"));
const CreateDeck = lazyWithPreload(() => import("./components/CreateDeck"));
const Community = lazyWithPreload(() => import("./components/Community"));
const CommunityDeckScreen = lazyWithPreload(() => import("./components/CommunityDeckScreen"));
const LearnSetup = lazyWithPreload(() => import("./components/LearnSetup"));
const LearnSession = lazyWithPreload(() => import("./components/LearnSession"));
const TestSetup = lazyWithPreload(() => import("./components/TestSetup"));
const TestSessionPage = lazyWithPreload(() => import("./components/TestSessionPage"));
const TestResults = lazyWithPreload(() => import("./components/TestResults"));
const ListStudy = lazyWithPreload(() => import("./components/ListStudy"));
const Account = lazyWithPreload(() => import("./components/Account"));
const Sources = lazyWithPreload(() => import("./components/Sources"));
const BookDetailScreen = lazyWithPreload(() => import("./components/BookDetailScreen"));
const CreateBookWizard = lazyWithPreload(() => import("./components/create-book/CreateBookWizard"));
const VerifyEmail = lazyWithPreload(() => import("./components/VerifyEmail"));
const ForgotPassword = lazyWithPreload(() => import("./components/ForgotPassword"));
const AdminRoute = lazyWithPreload(() => import("./components/AdminRoute"));
const AdminLayout = lazyWithPreload(() => import("./components/AdminLayout"));
const AdminDashboard = lazyWithPreload(() => import("./components/AdminDashboard"));
const AdminUsers = lazyWithPreload(() => import("./components/AdminUsers"));
const AdminUserDetail = lazyWithPreload(() => import("./components/AdminUserDetail"));
const AdminAuditLogs = lazyWithPreload(() => import("./components/AdminAuditLogs"));

const routePreloadMap = {
  "/": Dashboard,
  "/community": Community,
  "/create": CreateDeck,
  "/account": Account,
  "/login": Auth,
};

function triggerRoutePreload(to) {
  const component = routePreloadMap[to];
  if (component && typeof component.preload === "function") {
    component.preload();
  }
}

function RouteLoading() {
  return (
    <div className="mx-auto flex min-h-52 max-w-6xl items-center justify-center px-4" role="status">
      <span className="text-sm font-medium text-slate-500">Đang tải trang…</span>
    </div>
  );
}

export const PrivateRoute = ({ children }) => {
  const hasSession = hasStoredAuthSession();
  const location = useLocation();
  return hasSession ? children : <Navigate to="/login" replace state={{ from: location }} />;
};

function MobileBottomNav() {
  const { pathname, search, state } = useLocation();
  const searchParams = new URLSearchParams(search);
  const sourceParam = searchParams.get("source");
  const returnTo = state?.returnTo;
  const isCommunitySource = sourceParam === "community" || (typeof returnTo === "string" && (returnTo.includes("source=community") || returnTo.startsWith("/community")));
  const isCommunityActive = pathname === "/community"
    || pathname.startsWith("/community/")
    || (pathname.startsWith("/books/") && sourceParam === "community")
    || (isCommunitySource && (pathname === "/study" || pathname.startsWith("/decks/")));
  const isLibraryActive = !isCommunityActive && (pathname === "/" || pathname === "/study" || pathname.startsWith("/decks/") || pathname.startsWith("/books/"));

  const items = [
    { to: "/", label: "Thư viện", icon: FaBook, active: isLibraryActive },
    { to: "/community", label: "Cộng đồng", icon: FaGlobe, active: isCommunityActive },
    { to: "/create", label: "Tạo bộ mới", icon: FaPlus, active: pathname === "/create" },
    { to: "/account", label: "Tài khoản", icon: FaUser, active: pathname.startsWith("/account") },
  ];

  return (
    <nav className="mobile-bottom-nav" aria-label="Điều hướng nhanh">
      {items.map(({ to, label, icon: Icon, active }) => {
        const navIcon = React.createElement(Icon, { "aria-hidden": true });
        return (
          <Link
            key={to}
            to={to}
            onMouseEnter={() => triggerRoutePreload(to)}
            onFocus={() => triggerRoutePreload(to)}
            aria-current={active ? "page" : undefined}
            className={`mobile-bottom-link ${active ? "is-active" : ""} ${to === "/create" ? "mobile-bottom-primary" : ""}`}
          >
            {to === "/create" ? <span className="mobile-create-icon">{navIcon}</span> : navIcon}
            <span>{label}</span>
          </Link>
        );
      })}
    </nav>
  );
}

function MobileNavigation({ isLoggedIn }) {
  const { pathname, search } = useLocation();

  if (/^\/decks\/[^/]+\/(?:learn|test)\/session\//.test(pathname)) return null;

  const isCommunityBook = pathname.startsWith("/books/")
    && new URLSearchParams(search).get("source") === "community";
  const isPublicCommunitySurface = pathname === "/community"
    || pathname.startsWith("/community/")
    || isCommunityBook;

  if (!isLoggedIn && !isPublicCommunitySurface) return null;
  const collectionSurface = pathname === "/community" ? "community" : "library";
  return (
    <>
      <QuickActionMenu
        key={pathname}
        mode={collectionSurface}
        visible={pathname === "/" || pathname === "/community"}
      />
      <MobileBottomNav />
    </>
  );
}

function App() {
  const [isLoggedIn, setIsLoggedIn] = useState(hasStoredAuthSession());
  const [account, setAccount] = useState(null);

  useEffect(() => {
    const syncAuthState = () => setIsLoggedIn(hasStoredAuthSession());
    window.addEventListener("auth:tokens-changed", syncAuthState);
    window.addEventListener("storage", syncAuthState);
    return () => {
      window.removeEventListener("auth:tokens-changed", syncAuthState);
      window.removeEventListener("storage", syncAuthState);
    };
  }, []);

  useEffect(() => {
    let active = true;
    if (!isLoggedIn) {
      setAccount(null);
      return () => { active = false; };
    }
    getDeduped("account/")
      .then((response) => { if (active) setAccount(response.data); })
      .catch(() => { if (active) setAccount(null); });
    return () => { active = false; };
  }, [isLoggedIn]);

  useEffect(() => {
    // Preload primary route chunks in background idle time
    const timer = setTimeout(() => {
      triggerRoutePreload("/community");
      triggerRoutePreload("/");
      triggerRoutePreload("/account");
    }, 1000);
    return () => clearTimeout(timer);
  }, []);

  const handleLogout = async () => {
    const refresh = getRefreshToken();
    try {
      if (refresh) await api.post("logout/", { refresh });
    } finally {
      clearTokens();
      setIsLoggedIn(false);
      setAccount(null);
      window.location.href = "/login";
    }
  };

  return (
    <Router>
      <div className="app-frame min-h-screen bg-gray-50 font-sans text-gray-800">
        <nav className="site-nav sticky top-0 z-50 border-b border-slate-100 bg-white/95 shadow-sm backdrop-blur">
          <div className="site-nav-inner mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2 px-4 py-2.5 sm:flex-nowrap sm:gap-4 sm:py-3">
            <Link
              to="/"
              onMouseEnter={() => triggerRoutePreload("/")}
              onFocus={() => triggerRoutePreload("/")}
              className="site-brand flex shrink-0 items-center gap-2 rounded text-lg font-extrabold text-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-500 sm:text-2xl"
            >
              <picture className="contents">
                <source type="image/webp" srcSet="/vni-learning-logo-96.webp" />
                <img src="/vni-learning-logo-192.png" width="36" height="36" alt="" aria-hidden="true" decoding="async" fetchPriority="high" className="h-8 w-8 rounded-lg object-cover sm:h-9 sm:w-9" />
              </picture>
              <span>VNI-LEARNING</span>
            </Link>

            <div className="site-nav-links flex min-w-0 items-center justify-end gap-x-3 gap-y-2 text-sm font-medium sm:gap-6 sm:text-base">
              <Link
                to="/community"
                onMouseEnter={() => triggerRoutePreload("/community")}
                onFocus={() => triggerRoutePreload("/community")}
                className="rounded text-gray-600 transition hover:text-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-500"
              >
                Cộng đồng
              </Link>
              {isLoggedIn ? (
                <>
                  <Link
                    to="/"
                    onMouseEnter={() => triggerRoutePreload("/")}
                    onFocus={() => triggerRoutePreload("/")}
                    className="rounded text-gray-600 transition hover:text-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-500"
                  >
                    Thư viện
                  </Link>
                  <AccountMenu account={account} onLogout={handleLogout} />
                </>
              ) : (
                <Link to="/login" className="rounded font-bold text-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-500">Đăng nhập</Link>
              )}
            </div>
          </div>
        </nav>

        <Suspense fallback={<RouteLoading />}>
          <Routes>
          <Route path="/login" element={<Auth setIsLoggedIn={setIsLoggedIn} />} />
          <Route path="/register" element={<Auth setIsLoggedIn={setIsLoggedIn} initialMode="register" />} />
          <Route path="/verify-email" element={<VerifyEmail />} />
          <Route path="/forgot-password" element={<ForgotPassword />} />
          <Route path="/admin-console" element={<PrivateRoute><AdminRoute><AdminLayout onLogout={handleLogout} /></AdminRoute></PrivateRoute>}>
            <Route index element={<AdminDashboard />} />
            <Route path="users" element={<AdminUsers />} />
            <Route path="users/:userId" element={<AdminUserDetail />} />
            <Route path="audit-logs" element={<AdminAuditLogs />} />
          </Route>
          <Route path="/account" element={<PrivateRoute><Account onAccountUpdated={setAccount} onLogout={handleLogout} /></PrivateRoute>} />
          <Route path="/sources" element={<Sources />} />
          <Route path="/community" element={<Community />} />
          <Route path="/community/decks/:deckId" element={<CommunityDeckScreen />} />
          <Route path="/books/create" element={<PrivateRoute><CreateBookWizard /></PrivateRoute>} />
          <Route path="/books/:bookId" element={<BookDetailScreen account={account} accountReady={account !== null} isLoggedIn={isLoggedIn} />} />
          <Route path="/" element={<PrivateRoute><Dashboard account={account} /></PrivateRoute>} />
          <Route path="/create" element={<PrivateRoute><CreateDeck /></PrivateRoute>} />
          <Route path="/study" element={<PrivateRoute><CreateDeck /></PrivateRoute>} />
          <Route path="/decks/:deckId/learn" element={<PrivateRoute><LearnSetup /></PrivateRoute>} />
          <Route path="/decks/:deckId/list" element={<PrivateRoute><ListStudy /></PrivateRoute>} />
          <Route path="/decks/:deckId/learn/session/:sessionId" element={<PrivateRoute><LearnSession /></PrivateRoute>} />
          <Route path="/decks/:deckId/test" element={<PrivateRoute><TestSetup /></PrivateRoute>} />
          <Route path="/decks/:deckId/test/session/:sessionId" element={<PrivateRoute><TestSessionPage /></PrivateRoute>} />
          <Route path="/decks/:deckId/test/session/:sessionId/results" element={<PrivateRoute><TestResults /></PrivateRoute>} />
          </Routes>
        </Suspense>
        <MobileNavigation isLoggedIn={isLoggedIn} />
        <MobileDialogHost />
      </div>
    </Router>
  );
}

export default App;
