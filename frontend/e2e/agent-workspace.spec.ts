import { expect, test, type Page, type Route } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

type Task = {
  task_id: string
  agent_id: string
  objective: string
  state: string
  attempt: number
  dependencies: string[]
  output: Record<string, unknown> | null
  error: string | null
}

type Workflow = {
  workflow_id: string
  state: string
  goal: string
  tasks: Task[]
  result: Record<string, unknown> | null
  created_at: string
  updated_at: string
}

function makeWorkflow(state: string, goal = 'Persisted robotics review'): Workflow {
  return {
    workflow_id: 'workflow-e2e-001',
    state,
    goal,
    tasks: [{
      task_id: 'task-e2e-001',
      agent_id: 'research',
      objective: 'Review robotics evidence and summarize findings',
      state,
      attempt: state === 'SUCCEEDED' ? 1 : 0,
      dependencies: [],
      output: state === 'SUCCEEDED' ? { summary: 'Verified test output' } : null,
      error: null,
    }],
    result: state === 'SUCCEEDED' ? { validated: true, task_count: 1 } : null,
    created_at: '2026-11-17T10:00:00Z',
    updated_at: '2026-11-17T10:00:00Z',
  }
}

async function mockBackend(page: Page, initial: Workflow[] = []) {
  let workflows = initial
  await page.route('**/api/v1/**', async (route: Route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname.replace('/api/v1', '')
    const method = request.method()

    if (path === '/session') {
      return route.fulfill({ json: { token_type: 'Bearer', access_token: 'e2e-local-token' } })
    }
    if (path === '/health') {
      return route.fulfill({ json: { status: 'ok', service: 'sparkle', version: '0.2.0', request_id: 'e2e' } })
    }
    if (path === '/identity/profile') {
      return route.fulfill({ status: 404, json: { detail: 'profile not created in test' } })
    }
    if (path === '/knowledge/sources' || path === '/knowledge/claims') {
      return route.fulfill({ json: [] })
    }
    if (path === '/governance/catalog') {
      return route.fulfill({ json: { agents: [], adapters: [] } })
    }
    if (path === '/governance/proposals' || path === '/governance/capability-grants' ||
        path === '/governance/audit' || path === '/governance/workspaces') {
      return route.fulfill({ json: [] })
    }
    if (path === '/agents') {
      return route.fulfill({
        json: {
          agents: [{
            id: 'research',
            name: 'Research Agent',
            version: '1.0.0',
            description: 'Evidence gathering and source assessment',
            capabilities: ['research', 'source_analysis'],
            max_concurrency: 2,
            max_delegation_depth: 2,
            allowed_tools: [],
            requires_governance: true,
          }],
        },
      })
    }
    if (path === '/workflows' && method === 'GET') {
      return route.fulfill({ json: { items: workflows, limit: 50, offset: 0 } })
    }
    if (path === '/workflows' && method === 'POST') {
      const body = request.postDataJSON() as { goal: string; budget: { max_runtime_seconds: number } }
      const created = makeWorkflow('QUEUED', body.goal)
      workflows = [created, ...workflows]
      return route.fulfill({ status: 202, json: created })
    }
    const workflowMatch = path.match(/^\/workflows\/([^/]+)(?:\/(run|cancel))?$/)
    if (workflowMatch) {
      const workflowId = workflowMatch[1]
      const action = workflowMatch[2]
      const current = workflows.find((item) => item.workflow_id === workflowId)
      if (!current) return route.fulfill({ status: 404, json: { detail: 'workflow not found' } })
      if (action === 'run' && method === 'POST') {
        const completed = makeWorkflow('SUCCEEDED', current.goal)
        workflows = workflows.map((item) => item.workflow_id === workflowId ? completed : item)
        return route.fulfill({ json: completed })
      }
      if (action === 'cancel' && method === 'POST') {
        const cancelled = makeWorkflow('CANCELLED', current.goal)
        workflows = workflows.map((item) => item.workflow_id === workflowId ? cancelled : item)
        return route.fulfill({ json: cancelled })
      }
      return route.fulfill({ json: current })
    }
    return route.fulfill({ json: method === 'GET' ? [] : {} })
  })
}

test('loads persisted workflow history after browser navigation', async ({ page }) => {
  await mockBackend(page, [makeWorkflow('SUCCEEDED', 'Persisted robotics review')])
  await page.goto('/agents')
  await expect(page.locator('.agent-workspace').getByRole('heading', { name: 'Agent workspace' })).toBeVisible()
  await expect(page.getByText('Research Agent')).toBeVisible()
  await expect(page.getByText('Persisted robotics review', { exact: true })).toBeVisible()
  await expect(page.getByText('SUCCEEDED').first()).toBeVisible()
})

test('exposes all 14 workspaces and labels unavailable capabilities honestly', async ({ page }) => {
  await mockBackend(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/dashboard')

  const navigation = page.getByRole('navigation', { name: 'Primary workspace navigation' })
  await expect(navigation.getByRole('link')).toHaveCount(14)
  await page.getByRole('button', { name: 'Open navigation' }).click()
  await navigation.getByRole('link', { name: /Research Workspace/ }).click()
  await expect(page.getByRole('heading', { name: 'Research Workspace', level: 2 })).toBeVisible()
  await expect(page.getByText(/intentionally not simulated/i)).toBeVisible()
})


test('dashboard and agent workspace pass automated accessibility checks', async ({ page }) => {
  await mockBackend(page)
  await page.goto('/dashboard')
  const dashboardAudit = await new AxeBuilder({ page }).analyze()
  expect(dashboardAudit.violations, JSON.stringify(dashboardAudit.violations, null, 2)).toEqual([])

  await page.goto('/agents')
  const agentAudit = await new AxeBuilder({ page }).analyze()
  expect(agentAudit.violations, JSON.stringify(agentAudit.violations, null, 2)).toEqual([])
})


test('all 14 workspace routes pass automated accessibility checks', async ({ page }) => {
  await mockBackend(page)
  const routes = [
    '/dashboard', '/conversation', '/agents', '/tasks', '/memory', '/knowledge',
    '/research', '/learning', '/coding', '/rnd', '/automations', '/settings',
    '/security', '/audit',
  ]
  for (const path of routes) {
    await page.goto(path)
    await page.waitForLoadState('networkidle')
    const audit = await new AxeBuilder({ page }).analyze()
    expect(audit.violations, path + ': ' + JSON.stringify(audit.violations, null, 2)).toEqual([])
  }
})


test('submits a workflow and explicitly runs it', async ({ page }) => {
  await mockBackend(page)
  await page.goto('/agents')
  await expect(page.locator('.agent-workspace').getByRole('heading', { name: 'Agent workspace' })).toBeVisible()

  await page.getByPlaceholder('Describe the outcome you need. The planner allocates work to registered agents.')
    .fill('Research current robotics deployment opportunities')
  await page.getByRole('button', { name: 'SUBMIT WORKFLOW' }).click()

  await expect(page.getByRole('button', { name: 'RUN WORKFLOW' })).toBeVisible()
  await page.getByRole('button', { name: 'RUN WORKFLOW' }).click()
  await expect(page.getByText('SUCCEEDED').first()).toBeVisible()
  await expect(page.getByText('Verified test output')).toBeVisible()
})
