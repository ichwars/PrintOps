import { useTranslation } from 'react-i18next';
import interfaceI18n from "./i18n";
import { Component, Suspense, type ReactNode, type ErrorInfo } from 'react';
import { isChunkLoadError, lazyPage } from './utils/lazyPage';
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Layout, getDefaultView } from './components/Layout';
import { useWebSocket } from './hooks/useWebSocket';
import { useStreamTokenSync } from './hooks/useCameraStreamToken';
import { ThemeProvider } from './contexts/ThemeContext';
import { ToastProvider } from './contexts/ToastContext';
import { SliceJobTrackerProvider } from './contexts/SliceJobTrackerContext';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { AuthRetrying } from './components/AuthRetrying';
import { ColorCatalogProvider } from './contexts/ColorCatalogContext';
import { SpoolBuddyLayout } from './components/spoolbuddy/SpoolBuddyLayout';
import { usePrintProgressTitle } from './hooks/usePrintProgressTitle';

const PrintersPage = lazyPage(() => import('./pages/PrintersPage').then(({ PrintersPage }) => ({ default: PrintersPage })));
const ArchivesPage = lazyPage(() => import('./pages/ArchivesPage').then(({ ArchivesPage }) => ({ default: ArchivesPage })));
const QueuePage = lazyPage(() => import('./pages/QueuePage').then(({ QueuePage }) => ({ default: QueuePage })));
const StatsPage = lazyPage(() => import('./pages/StatsPage').then(({ StatsPage }) => ({ default: StatsPage })));
const BusinessDashboardPage = lazyPage(() => import('./pages/BusinessDashboardPage').then(({ BusinessDashboardPage }) => ({ default: BusinessDashboardPage })));
const SettingsPage = lazyPage(() => import('./pages/SettingsPage').then(({ SettingsPage }) => ({ default: SettingsPage })));
const LexwareSettingsPage = lazyPage(() => import('./pages/LexwareSettingsPage'));
const ProfilesPage = lazyPage(() => import('./pages/ProfilesPage').then(({ ProfilesPage }) => ({ default: ProfilesPage })));
const MaintenancePage = lazyPage(() => import('./pages/MaintenancePage').then(({ MaintenancePage }) => ({ default: MaintenancePage })));
const ProjectsPage = lazyPage(() => import('./pages/ProjectsPage').then(({ ProjectsPage }) => ({ default: ProjectsPage })));
const ProjectDetailPage = lazyPage(() => import('./pages/ProjectDetailPage').then(({ ProjectDetailPage }) => ({ default: ProjectDetailPage })));
const FileManagerPage = lazyPage(() => import('./pages/FileManagerPage').then(({ FileManagerPage }) => ({ default: FileManagerPage })));
const LibraryTrashPage = lazyPage(() => import('./pages/LibraryTrashPage').then(({ LibraryTrashPage }) => ({ default: LibraryTrashPage })));
const WarehousePage = lazyPage(() => import('./pages/WarehousePage').then(({ WarehousePage }) => ({ default: WarehousePage })));
const WarehouseGoodsPage = lazyPage(() => import('./pages/WarehouseGoodsPage').then(({ WarehouseGoodsPage }) => ({ default: WarehouseGoodsPage })));
const WarehouseReorderPage = lazyPage(() => import('./pages/WarehouseReorderPage').then(({ WarehouseReorderPage }) => ({ default: WarehouseReorderPage })));
const WarehousePurchaseOrdersPage = lazyPage(() => import('./pages/WarehousePurchaseOrdersPage').then(({ WarehousePurchaseOrdersPage }) => ({ default: WarehousePurchaseOrdersPage })));
const LexwareDocumentsPage = lazyPage(() => import('./pages/LexwareDocumentsPage'));
const SmallPartsPage = lazyPage(() => import('./pages/SmallPartsPage').then(({ SmallPartsPage }) => ({ default: SmallPartsPage })));
const SuppliersPage = lazyPage(() => import('./pages/SuppliersPage').then(({ SuppliersPage }) => ({ default: SuppliersPage })));
const OrdersPage = lazyPage(() => import('./pages/OrdersPage').then(({ OrdersPage }) => ({ default: OrdersPage })));
const OrdersOverviewPage = lazyPage(() => import('./pages/OrdersOverviewPage').then(({ OrdersOverviewPage }) => ({ default: OrdersOverviewPage })));
const OffersPage = lazyPage(() => import('./pages/OffersPage').then(({ OffersPage }) => ({ default: OffersPage })));
const ReceivablesPage = lazyPage(() => import('./pages/ReceivablesPage').then(({ ReceivablesPage }) => ({ default: ReceivablesPage })));
const LiquidityForecastPage = lazyPage(() => import('./pages/LiquidityForecastPage').then(({ LiquidityForecastPage }) => ({ default: LiquidityForecastPage })));
const IncomingDocumentsPage = lazyPage(() => import('./pages/IncomingDocumentsPage').then(({ IncomingDocumentsPage }) => ({ default: IncomingDocumentsPage })));
const OrderDetailPage = lazyPage(() => import('./pages/OrderDetailPage').then(({ OrderDetailPage }) => ({ default: OrderDetailPage })));
const OrdersCustomersPage = lazyPage(() => import('./pages/OrdersCustomersPage').then(({ OrdersCustomersPage }) => ({ default: OrdersCustomersPage })));
const CustomerFilePage = lazyPage(() => import('./pages/CustomerFilePage').then(({ default: page }) => ({ default: page })));
const CalculationsPage = lazyPage(() => import('./pages/CalculationsPage').then(({ CalculationsPage }) => ({ default: CalculationsPage })));
const CameraPage = lazyPage(() => import('./pages/CameraPage').then(({ CameraPage }) => ({ default: CameraPage })));
const CamWallPage = lazyPage(() => import('./pages/CamWallPage').then(({ CamWallPage }) => ({ default: CamWallPage })));
const StreamOverlayPage = lazyPage(() => import('./pages/StreamOverlayPage').then(({ StreamOverlayPage }) => ({ default: StreamOverlayPage })));
const ExternalLinkPage = lazyPage(() => import('./pages/ExternalLinkPage').then(({ ExternalLinkPage }) => ({ default: ExternalLinkPage })));
const GroupEditPage = lazyPage(() => import('./pages/GroupEditPage').then(({ GroupEditPage }) => ({ default: GroupEditPage })));
const InventoryPage = lazyPage(() => import('./pages/InventoryPage'));
const MakerworldPage = lazyPage(() => import('./pages/MakerworldPage').then(({ MakerworldPage }) => ({ default: MakerworldPage })));
const MakerworldShareTargetPage = lazyPage(() => import('./pages/MakerworldShareTargetPage').then(({ MakerworldShareTargetPage }) => ({ default: MakerworldShareTargetPage })));
const SystemInfoPage = lazyPage(() => import('./pages/SystemInfoPage').then(({ SystemInfoPage }) => ({ default: SystemInfoPage })));
const LoginPage = lazyPage(() => import('./pages/LoginPage').then(({ LoginPage }) => ({ default: LoginPage })));
// The customer portal is a separate identity type (#641): own route, own cookie,
// no ProtectedRoute — an anonymous visitor must never touch the internal session.
const PortalPage = lazyPage(() => import('./pages/portal/PortalPage').then(({ PortalPage }) => ({ default: PortalPage })));
const SetupPage = lazyPage(() => import('./pages/SetupPage').then(({ SetupPage }) => ({ default: SetupPage })));
const NotificationsPage = lazyPage(() => import('./pages/NotificationsPage').then(({ NotificationsPage }) => ({ default: NotificationsPage })));
const GCodeViewerPage = lazyPage(() => import('./pages/GCodeViewerPage').then(({ GCodeViewerPage }) => ({ default: GCodeViewerPage })));
const SpoolBuddyDashboard = lazyPage(() => import('./pages/spoolbuddy/SpoolBuddyDashboard').then(({ SpoolBuddyDashboard }) => ({ default: SpoolBuddyDashboard })));
const SpoolBuddyAmsPage = lazyPage(() => import('./pages/spoolbuddy/SpoolBuddyAmsPage').then(({ SpoolBuddyAmsPage }) => ({ default: SpoolBuddyAmsPage })));
const SpoolBuddySettingsPage = lazyPage(() => import('./pages/spoolbuddy/SpoolBuddySettingsPage').then(({ SpoolBuddySettingsPage }) => ({ default: SpoolBuddySettingsPage })));
const SpoolBuddyCalibrationPage = lazyPage(() => import('./pages/spoolbuddy/SpoolBuddyCalibrationPage').then(({ SpoolBuddyCalibrationPage }) => ({ default: SpoolBuddyCalibrationPage })));
const SpoolBuddyWriteTagPage = lazyPage(() => import('./pages/spoolbuddy/SpoolBuddyWriteTagPage').then(({ SpoolBuddyWriteTagPage }) => ({ default: SpoolBuddyWriteTagPage })));
const SpoolBuddyInventoryPage = lazyPage(() => import('./pages/spoolbuddy/SpoolBuddyInventoryPage').then(({ SpoolBuddyInventoryPage }) => ({ default: SpoolBuddyInventoryPage })));
class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null; errorInfo: ErrorInfo | null }> {
  state = { error: null as Error | null, errorInfo: null as ErrorInfo | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    this.setState({ errorInfo });
    console.error('React crash:', error, errorInfo);
  }

  render() {
    if (this.state.error) {
      return (
        <div style={{ padding: 24, color: '#ef4444', backgroundColor: '#18181b', minHeight: '100vh', fontFamily: 'monospace' }}>
          <h1 style={{ fontSize: 20, marginBottom: 12 }}>{interfaceI18n.t("orders.runtimeInterface.uICrash")}</h1>
          <pre style={{ whiteSpace: 'pre-wrap', fontSize: 14 }}>{this.state.error.message}</pre>
          <pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, color: '#a1a1aa', marginTop: 12 }}>
            {this.state.error.stack}
          </pre>
          <button
            onClick={() => {
              if (isChunkLoadError(this.state.error)) window.location.reload();
              else this.setState({ error: null, errorInfo: null });
            }}
            style={{ marginTop: 16, padding: '8px 16px', backgroundColor: '#3b82f6', color: '#fff', border: 'none', borderRadius: 8, cursor: 'pointer' }}
          >
            {interfaceI18n.t("common.retry")}
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 1000 * 60,
      retry: 1,
    },
  },
});

function StreamTokenSync() {
  useStreamTokenSync();
  return null;
}

function LegacyInventoryRedirect() {
  const { search, hash } = useLocation();
  return <Navigate to={{ pathname: '/warehouse/filament', search, hash }} replace />;
}

function RouteFallback() {
  const { t: translateInterface } = useTranslation();
  return (
    <div className="min-h-screen flex items-center justify-center" role="status" aria-live="polite">
      {translateInterface("common.loading")}
    </div>
  );
}

function WebSocketProvider({ children }: { children: React.ReactNode }) {
  useWebSocket();
  usePrintProgressTitle();
  return <>{children}</>;
}

const ConnectAuthorizePage = lazyPage(() => import('./pages/ConnectAuthorizePage').then(m => ({ default: m.ConnectAuthorizePage })));
const ConnectSlicerPage = lazyPage(() => import('./pages/ConnectSlicerPage').then(m => ({ default: m.ConnectSlicerPage })));

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { t: translateInterface } = useTranslation();
  const { authEnabled, loading, authRetrying, user } = useAuth();
  const location = useLocation();

  if (authRetrying) return <AuthRetrying />;

  if (loading) {
    return <div className="min-h-screen flex items-center justify-center">{translateInterface("common.loading")}</div>;
  }

  if (authEnabled && !user) {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  return <>{children}</>;
}

function PermissionRoute({ permission, permissions, children, adminOnly }: {
  permission?: string;
  // Several permissions are required together, not one of them: the endpoints
  // behind the page demand all of them (#640).
  permissions?: string[];
  children: React.ReactNode;
  adminOnly?: boolean;
}) {
  const { t: translateInterface } = useTranslation();
  // Permission-gated route: any user with the given permission can enter, not
  // just admins. Individual components below this guard apply their own
  // per-action permission checks. Used for pages where delegation is supported
  // (e.g. settings:read grants read-only access to Settings; specific tabs
  // require their own permissions like users:read, groups:update, etc.).
  const { authEnabled, loading, authRetrying, user, isAdmin, hasPermission } = useAuth();
  const location = useLocation();

  if (authRetrying) return <AuthRetrying />;

  if (loading) {
    return <div className="min-h-screen flex items-center justify-center">{translateInterface("common.loading")}</div>;
  }

  // Auth disabled → open access (backward compatibility)
  if (!authEnabled) {
    return <>{children}</>;
  }

  if (!user) {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  const required = permissions ?? (permission ? [permission] : []);
  if ((adminOnly && !isAdmin) || !required.every((entry) => hasPermission(entry as Parameters<typeof hasPermission>[0]))) {
    return <Navigate to="/" replace />;
  }

  return <>{children}</>;
}

function SettingsRoute() {
  const { authEnabled, hasPermission } = useAuth();
  if (authEnabled && !hasPermission('settings:read') && hasPermission('accounting_integrations:manage')) {
    return <PermissionRoute permission="accounting_integrations:manage"><LexwareSettingsPage /></PermissionRoute>;
  }
  return <PermissionRoute permission="settings:read"><SettingsPage /></PermissionRoute>;
}

function SetupRoute({ children }: { children: React.ReactNode }) {
  const { t: translateInterface } = useTranslation();
  const { authEnabled, loading, authRetrying } = useAuth();

  if (authRetrying) return <AuthRetrying />;

  if (loading) {
    return <div className="min-h-screen flex items-center justify-center">{translateInterface("common.loading")}</div>;
  }

  // If auth is already enabled, redirect to login
  // Otherwise, allow access to setup page (even if setup was completed before)
  // This allows users to enable auth later if they skipped it during initial setup
  if (authEnabled) {
    return <Navigate to="/login" replace />;
  }

  return <>{children}</>;
}

function App() {
  return (
    <ErrorBoundary>
      <ToastProvider>
        <QueryClientProvider client={queryClient}>
          <AuthProvider>
            {/* ThemeProvider sits inside AuthProvider so its initial
                ``api.getUiFlags()`` fetch can wait for AuthContext to
                resolve — otherwise it fires unconditionally on every
                login page load and returns 401. ErrorBoundary uses
                inline styles, so a missing theme on a crash screen is
                not a regression. */}
            <ThemeProvider>
            <ColorCatalogProvider>
            <SliceJobTrackerProvider>
            <StreamTokenSync />
            <BrowserRouter>
              <Suspense fallback={<RouteFallback />}>
              <Routes>
                {/* Setup page - only accessible if auth not enabled */}
                <Route path="/setup" element={<SetupRoute><SetupPage /></SetupRoute>} />

                {/* Login page */}
                <Route path="/login" element={<LoginPage />} />

                {/* Customer portal - standalone, own cookie session (#641) */}
                <Route path="/portal" element={<PortalPage />} />

                {/* Camera page - standalone, no layout, no WebSocket (doesn't need real-time updates) */}
                <Route path="/camera/:printerId" element={<CameraPage />} />

                {/* Cam Wall page - standalone, supports token-authenticated kiosk mode */}
                <Route path="/connect/authorize" element={<ProtectedRoute><ConnectAuthorizePage /></ProtectedRoute>} />
                <Route path="/camwall" element={<CamWallPage />} />

                {/* Stream overlay page - standalone for OBS/streaming embeds, no auth required */}
                <Route path="/overlay/:printerId" element={<StreamOverlayPage />} />

                {/* SpoolBuddy kiosk UI */}
                <Route element={<ProtectedRoute><WebSocketProvider><SpoolBuddyLayout /></WebSocketProvider></ProtectedRoute>}>
                  <Route path="spoolbuddy" element={<SpoolBuddyDashboard />} />
                  <Route path="spoolbuddy/ams" element={<SpoolBuddyAmsPage />} />
                  <Route path="spoolbuddy/write-tag" element={<SpoolBuddyWriteTagPage />} />
                  <Route path="spoolbuddy/inventory" element={<SpoolBuddyInventoryPage />} />
                  <Route path="spoolbuddy/settings" element={<SpoolBuddySettingsPage />} />
                  <Route path="spoolbuddy/calibration" element={<SpoolBuddyCalibrationPage />} />
                </Route>

                {/* Main app with WebSocket for real-time updates */}
                <Route element={<ProtectedRoute><WebSocketProvider><Layout /></WebSocketProvider></ProtectedRoute>}>
                  <Route index element={<Navigate to={getDefaultView()} replace />} />
                  <Route path="dashboard" element={<StatsPage />} />
                  <Route path="business-dashboard" element={<BusinessDashboardPage />} />
                  <Route path="printers" element={<PrintersPage />} />
                  <Route path="archives" element={<ArchivesPage />} />
                  <Route path="queue" element={<QueuePage />} />
                  {/* Slicer Pipelines (#1425) — Pipelines tab lives on the
                      Print Queue page (Queue + History + Timeline +
                      Pipelines). Old standalone URL redirects. */}
                  <Route path="pipelines/runs" element={<Navigate to="/queue?tab=pipelines" replace />} />
                  <Route path="stats" element={<Navigate to="/dashboard" replace />} />
                  <Route path="profiles" element={<ProfilesPage />} />
                  <Route path="maintenance" element={<MaintenancePage />} />
                  <Route path="projects" element={<ProjectsPage />} />
                  <Route path="projects/:id" element={<ProjectDetailPage />} />
                  <Route path="warehouse" element={<WarehousePage />} />
                  <Route path="warehouse/filament" element={<InventoryPage />} />
                  <Route path="warehouse/parts" element={<SmallPartsPage />} />
                  <Route path="warehouse/stock" element={<PermissionRoute permission="inventory:read"><WarehouseGoodsPage /></PermissionRoute>} />
                  <Route path="warehouse/reorder" element={<PermissionRoute permission="inventory:read"><WarehouseReorderPage /></PermissionRoute>} />
                  <Route path="warehouse/purchase-orders" element={<PermissionRoute permission="inventory:read"><WarehousePurchaseOrdersPage /></PermissionRoute>} />
                  <Route path="warehouse/suppliers" element={<PermissionRoute permission="inventory:read"><SuppliersPage /></PermissionRoute>} />
                  <Route path="warehouse/material" element={<Navigate to="/warehouse/parts" replace />} />
                  <Route path="warehouse/goods" element={<Navigate to="/warehouse/stock" replace />} />
                  <Route path="inventory" element={<LegacyInventoryRedirect />} />
                  <Route path="orders" element={<OrdersOverviewPage />} />
                  <Route path="orders/:id" element={<OrderDetailPage />} />
                  <Route path="orders/customers" element={<OrdersCustomersPage />} />
                  <Route path="orders/customers/:id" element={<CustomerFilePage />} />
                  <Route path="orders/calculation" element={<CalculationsPage />} />
                  <Route path="orders/offers" element={<OffersPage />} />
                  <Route path="orders/receivables" element={<PermissionRoute permissions={['commercial_documents:read', 'payments:read']}><ReceivablesPage /></PermissionRoute>} />
                  <Route path="orders/liquidity" element={<PermissionRoute permission="commercial_documents:read"><LiquidityForecastPage /></PermissionRoute>} />
                  <Route path="orders/invoices" element={<OrdersPage />} />
                  <Route path="orders/incoming" element={<PermissionRoute permission="incoming_documents:read"><IncomingDocumentsPage /></PermissionRoute>} />
                  <Route path="orders/lexware" element={<PermissionRoute permission="commercial_documents:read"><LexwareDocumentsPage /></PermissionRoute>} />
                  <Route path="files" element={<FileManagerPage />} />
                  <Route path="files/trash" element={<LibraryTrashPage />} />
                  <Route path="makerworld" element={<PermissionRoute permission="makerworld:view"><MakerworldPage /></PermissionRoute>} />
                  <Route path="makerworld/share" element={<PermissionRoute permission="makerworld:view"><MakerworldShareTargetPage /></PermissionRoute>} />
                  <Route path="settings" element={<SettingsRoute />} />
                  <Route path="connect-slicer" element={<ConnectSlicerPage />} />
                  <Route path="groups/new" element={<PermissionRoute permission="groups:create" adminOnly><GroupEditPage /></PermissionRoute>} />
                  <Route path="groups/:id/edit" element={<PermissionRoute permission="groups:update" adminOnly><GroupEditPage /></PermissionRoute>} />
                  <Route path="users" element={<Navigate to="/settings?tab=users" replace />} />
                  <Route path="groups" element={<Navigate to="/settings?tab=users" replace />} />
                  <Route path="system" element={<SystemInfoPage />} />
                  <Route path="notifications" element={<NotificationsPage />} />
                  <Route path="gcode-viewer" element={<GCodeViewerPage />} />
                  <Route path="external/:id" element={<ExternalLinkPage />} />
                  <Route path="camera-tokens" element={<Navigate to="/settings?tab=printers-production&sub=cameras#card-camera-tokens" replace />} />
                </Route>
              </Routes>
              </Suspense>
            </BrowserRouter>
            </SliceJobTrackerProvider>
            </ColorCatalogProvider>
            </ThemeProvider>
          </AuthProvider>
        </QueryClientProvider>
      </ToastProvider>
    </ErrorBoundary>
  );
}

export default App;
