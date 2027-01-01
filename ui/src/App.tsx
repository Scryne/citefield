import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Tooltip } from '@base-ui/react/tooltip'
import { FileQuestion } from 'lucide-react'
import { Component, lazy, Suspense, useEffect, type ReactNode } from 'react'
import { AppShell, Page } from './components/AppShell'
import { Button, Card, EmptyState, ErrorNote, Skeleton } from './components/ui'
import { buttonClass } from './components/styles'
import { linkProps, useLocation } from './lib'
import { Overview } from './pages/Overview'

// Sayfa başına parça: tek JS dosyası 565 kB'tı. Açılış sayfası (Overview) ana parçada kalır, gerisi ilk ziyarette iner.
const Documents = lazy(() => import('./pages/Documents').then((m) => ({ default: m.Documents })))
const Review = lazy(() => import('./pages/Review').then((m) => ({ default: m.Review })))
const SchemaDetail = lazy(() => import('./pages/SchemaDetail').then((m) => ({ default: m.SchemaDetail })))
const Schemas = lazy(() => import('./pages/Schemas').then((m) => ({ default: m.Schemas })))
const Settings = lazy(() => import('./pages/Settings').then((m) => ({ default: m.Settings })))

function PageLoading() {
  return (
    <Page>
      <div aria-busy="true" aria-label="Loading" className="flex flex-col gap-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-40 w-full" />
      </div>
    </Page>
  )
}

/** A page that throws, or a page file that is gone after an upgrade, leaves the navigation and a way on. */
class PageBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) {
    return { error }
  }
  render() {
    if (!this.state.error) return this.props.children
    return (
      <Page>
        <div className="flex flex-col items-start gap-3">
          <ErrorNote>This page could not be shown: {this.state.error.message}</ErrorNote>
          <Button onClick={() => window.location.reload()}>Reload</Button>
        </div>
      </Page>
    )
  }
}

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } })

function route(path: string, query: URLSearchParams): { title: string; node: React.ReactNode } {
  const doc = path.match(/^\/d\/([\w-]+)$/)
  if (doc) return { title: 'Review', node: <Review key={doc[1]} id={doc[1]} /> }
  const schema = path.match(/^\/schemas\/([A-Za-z0-9_-]+)$/)
  if (path === '/') return { title: 'Overview', node: <Overview /> }
  if (path === '/documents') return { title: 'Documents', node: <Documents /> }
  if (path === '/schemas') return { title: 'Schemas', node: <Schemas /> }
  if (path === '/schemas/new')
    return { title: 'New schema', node: <SchemaDetail key="new" name={null} edit from={query.get('from')} /> }
  if (schema)
    return {
      title: schema[1],
      node: <SchemaDetail key={schema[1]} name={schema[1]} edit={query.has('edit')} from={null} />,
    }
  if (path === '/settings') return { title: 'Settings', node: <Settings /> }
  return {
    title: 'Not found',
    node: (
      <Page>
        <Card>
          <EmptyState
            icon={FileQuestion}
            title="This page does not exist"
            action={
              <a {...linkProps('/')} className={buttonClass('primary')}>
                Go to the overview
              </a>
            }
          >
            The address may be mistyped, or the document was deleted.
          </EmptyState>
        </Card>
      </Page>
    ),
  }
}

function Routes() {
  const { path, query } = useLocation()
  const { title, node } = route(path, query)
  useEffect(() => {
    document.title = `${title} · Citefield`
    window.scrollTo(0, 0)
  }, [title, path])
  return (
    <PageBoundary key={path}>
      <Suspense fallback={<PageLoading />}>{node}</Suspense>
    </PageBoundary>
  )
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <Tooltip.Provider delay={300}>
        <AppShell>
          <Routes />
        </AppShell>
      </Tooltip.Provider>
    </QueryClientProvider>
  )
}
