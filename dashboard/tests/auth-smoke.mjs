import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const origin = process.env.DASHBOARD_TEST_URL
const username = process.env.OPERATOR_USERNAME
const password = process.env.OPERATOR_PASSWORD
const token = process.env.OPERATOR_TOKEN
assert(origin && username && password && token, 'Missing auth smoke environment variables.')

const browser = await chromium.launch({
  channel: process.env.DASHBOARD_BROWSER_CHANNEL || 'chrome',
  headless: true,
})
const errors = []
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
page.on('pageerror', error => errors.push(error.message))

try {
  await page.goto(origin)
  await page.getByRole('heading', { name: 'Welcome to AgentTrust', exact: true }).waitFor()
  await page.getByRole('heading', { name: /Verified work/ }).waitFor()

  // Create account flow (registered user)
  await page.getByRole('button', { name: 'Create account', exact: true }).click()
  await page.getByRole('heading', { name: 'Create account', exact: true }).waitFor()
  await page.getByLabel('Full name').fill('Test Researcher')
  await page.getByLabel('Email address').fill('researcher@example.com')
  const regPw = page.locator('#register-password')
  assert.equal(await regPw.getAttribute('type'), 'password')
  await page.getByRole('button', { name: 'Show password', exact: true }).click()
  assert.equal(await regPw.getAttribute('type'), 'text')
  await regPw.fill('Strong!Pass123')
  await page.locator('#register-confirm').fill('Strong!Pass123')
  await page.getByRole('button', { name: 'Create account', exact: true }).click()
  await page.getByRole('heading', { name: 'Live Run', exact: true }).waitFor()
  await page.getByText('Test Researcher', { exact: true }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Emergency stop', exact: true }).count(), 0)
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await page.getByRole('heading', { name: 'Welcome to AgentTrust', exact: true }).waitFor()

  // Sign in with newly registered email + password
  await page.getByLabel('Email or username').fill('researcher@example.com')
  await page.locator('#operator-password').fill('Strong!Pass123')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('heading', { name: 'Live Run', exact: true }).waitFor()
  await page.getByText('Test Researcher', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await page.getByRole('heading', { name: 'Welcome to AgentTrust', exact: true }).waitFor()

  // Password visibility toggle on sign-in
  const passwordInput = page.locator('#operator-password')
  assert.equal(await passwordInput.getAttribute('type'), 'password')
  await page.getByRole('button', { name: 'Show password', exact: true }).click()
  assert.equal(await passwordInput.getAttribute('type'), 'text')
  await page.getByRole('button', { name: 'Hide password', exact: true }).click()
  assert.equal(await passwordInput.getAttribute('type'), 'password')

  // Invalid credentials rejected with generic message
  await page.getByLabel('Email or username').fill(username)
  await passwordInput.fill('wrong-password-123')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('alert').filter({ hasText: 'Invalid email or password.' }).waitFor()

  // Valid admin credentials grant access + Emergency stop visible
  await passwordInput.fill(password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('heading', { name: 'Live Run', exact: true }).waitFor()
  await page.getByText('Operator', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'Emergency stop', exact: true }).waitFor()
  await page.getByText('Network running', { exact: true }).waitFor()
  assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0)

  // Session persists across reload
  await page.reload()
  await page.getByRole('heading', { name: 'Live Run', exact: true }).waitFor()

  // Logout returns to Welcome to AgentTrust
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await page.getByRole('heading', { name: 'Welcome to AgentTrust', exact: true }).waitFor()

  // Secondary recovery-token sign-in works
  await page.getByRole('button', { name: 'Use a recovery token instead', exact: true }).click()
  await page.getByLabel('Recovery token').fill(token)
  await page.getByRole('button', { name: 'Connect with recovery token', exact: true }).click()
  await page.getByRole('heading', { name: 'Live Run', exact: true }).waitFor()

  // Laptop viewport check
  await page.setViewportSize({ width: 1180, height: 820 })
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'Overflow at laptop width')
  assert.deepEqual(errors, [])
  console.log('Auth UX Chrome smoke passed: login, password toggle, invalid feedback, reload, logout, recovery token.')
} finally {
  await browser.close()
}
