import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

// Runs last (alphabetical order), after review.spec.ts left the list empty.

/** A PDF with one line of text per entry, the rows the fake model reads, and a second page. */
function pdf(tag: string): Buffer {
  const stream = (lines: string[]) =>
    lines.map((t, i) => `BT /F1 12 Tf 72 ${760 - i * 24} Td (${t}) Tj ET`).join('\n')
  const first = stream(['COFFEE HOUSE', 'LATTE 4.50', 'MUFFIN 3.00', 'TOTAL 7.50', `ref ${tag}`])
  const second = stream(['ELSEWHERE printed again', 'AMOUNT 7.50 here'])
  const page = (content: number) =>
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 7 0 R >> >> /Contents ${content} 0 R >>`
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>',
    page(5),
    page(6),
    `<< /Length ${first.length} >>\nstream\n${first}\nendstream`,
    `<< /Length ${second.length} >>\nstream\n${second}\nendstream`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
  ]
  let out = '%PDF-1.4\n'
  const offsets = objects.map((o, i) => {
    const at = out.length
    out += `${i + 1} 0 obj\n${o}\nendobj\n`
    return at
  })
  const xref = out.length
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`
  out += offsets.map((o) => `${String(o).padStart(10, '0')} 00000 n \n`).join('')
  out += `trailer << /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`
  return Buffer.from(out, 'latin1')
}

async function addReceipt(request: APIRequestContext, name: string) {
  const r = await request.post('/api/documents', {
    multipart: { schema: 'receipt', file: { name, mimeType: 'application/pdf', buffer: pdf(name) } },
  })
  const { id } = await r.json()
  await expect.poll(async () => (await (await request.get(`/api/documents/${id}`)).json()).status).toBe('ready')
  return id as string
}

async function removeAll(request: APIRequestContext) {
  for (const d of await (await request.get('/api/documents')).json()) await request.delete(`/api/documents/${d.id}`)
}

const activeBox = (page: Page) => page.locator('rect[data-box-id][stroke="var(--color-ink-primary)"]')

test.beforeEach(({ request }) => removeAll(request))
test.afterAll(({ request }) => removeAll(request))

test('the first upload stays on screen until it is closed; a large and a repeated file are pointed out', async ({ page }) => {
  await page.goto('/')
  await page.evaluate(() => localStorage.setItem('citefield.upload.schema', 'deleted-long-ago'))
  await page.reload()
  await page.getByRole('button', { name: 'Upload documents' }).click()
  const dialog = page.getByRole('dialog', { name: 'Upload documents' })
  await expect(dialog.getByRole('combobox', { name: 'Schema' })).toHaveValue('invoice') // not the deleted one
  await dialog.getByRole('combobox', { name: 'Schema' }).selectOption('receipt')
  const file = (name: string, buffer = pdf('same')) => ({ name, mimeType: 'application/pdf', buffer })
  await dialog.locator('input[type=file]').setInputFiles([file('a.pdf'), file('b.pdf'), file('huge.pdf', Buffer.alloc(26 * 1024 * 1024))])
  await expect(dialog).toContainText('Not uploaded: larger than 25 MB')
  await dialog.getByRole('button', { name: 'Upload 2 files' }).click()
  await expect(dialog.getByText('Uploaded, reading now')).toHaveCount(2)
  await expect(dialog.getByText('The same file was uploaded before.')).toHaveCount(1)
  await dialog.getByRole('button', { name: 'View documents' }).click()
  await expect(page.getByRole('row', { name: /a\.pdf/ })).toBeVisible()
  await expect(page.getByRole('row', { name: /huge\.pdf/ })).toHaveCount(0)
})

test('an approval does not confirm a value that was changed in another window', async ({ page, request }) => {
  const id = await addReceipt(request, 'conflict.pdf')
  await page.goto(`/d/${id}`)
  const total = page.locator('[data-field-id]').first()
  await expect(total).toContainText('7.50')
  const doc = await (await request.get(`/api/documents/${id}`)).json()
  const field = doc.field_list.find((f: { name: string }) => f.name === 'total')
  await request.patch(`/api/documents/${id}/fields/${field.id}`, { data: { value: '9.99' } })
  await page.keyboard.press('a')
  await expect(page.getByRole('alert')).toContainText('changed by someone else')
  await expect(page.locator('[data-field-id]', { hasText: '9.99' })).toContainText('Corrected')
})

test('a cancelled draft is forgotten, and an emptied value says it is not on the document', async ({ page, request }) => {
  await page.goto(`/d/${await addReceipt(request, 'draft.pdf')}`)
  await expect(page.locator('[data-field-id]').first()).toContainText('7.50')
  await page.keyboard.press('e')
  await page.getByRole('textbox').fill('never saved')
  await page.keyboard.press('Escape')
  await page.keyboard.press('e')
  await expect(page.getByRole('textbox')).toHaveValue('7.50')
  await page.getByRole('textbox').fill('')
  await page.keyboard.press('Enter')
  await expect(page.locator('[data-field-id]', { hasText: 'Empty: not on the document' })).toContainText('Corrected')
  // the checks were done again without the total
  await page.getByRole('tab', { name: /Checks/ }).click()
  await expect(page.getByText(/not read: .*subtotal, total/).first()).toBeVisible()
})

test('a box can be moved to a word on another page with the mouse or the keyboard alone', async ({ page, request }) => {
  await page.goto(`/d/${await addReceipt(request, 'pages.pdf')}`)
  await expect(activeBox(page)).toHaveCount(1)
  await page.getByRole('button', { name: 'Fix box' }).click()
  await page.getByRole('checkbox', { name: '7.50' }).click() // drop the word on page 1
  await page.getByRole('button', { name: 'Next page' }).click()
  await expect(page.getByText('Page 2 of 2')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Save box' })).toBeDisabled()
  await page.getByRole('checkbox', { name: '7.50' }).focus()
  await page.keyboard.press('Space')
  await page.getByRole('button', { name: 'Save box' }).click()
  await expect(page.getByRole('button', { name: 'Save box' })).toHaveCount(0)
  await expect(activeBox(page)).toHaveCount(1)
  await expect(page.getByText('Page 2 of 2')).toBeVisible()
})

test('words that cannot be loaded and a page image that is missing are said, not left blank', async ({ page, request }) => {
  const id = await addReceipt(request, 'broken-parts.pdf')
  await page.route('**/words?page=*', (r) => r.fulfill({ status: 500, json: { detail: 'disk error' } }))
  await page.route('**/pages/1.png', (r) => r.fulfill({ status: 404, json: { detail: 'gone' } }))
  await page.goto(`/d/${id}`)
  await expect(page.getByText('The image of this page could not be loaded')).toBeVisible()
  await page.keyboard.press('c')
  await expect(page.getByText('The words of this page could not be loaded: disk error')).toBeVisible()
})

test('when one of several deletions fails, the dialog stays for that one only', async ({ page, request }) => {
  const stuck = await addReceipt(request, 'stuck.pdf')
  await addReceipt(request, 'goes.pdf')
  await page.route(`**/api/documents/${stuck}`, (r) => r.fulfill({ status: 500, json: { detail: 'database is locked' } }))
  await page.goto('/documents')
  await page.getByRole('checkbox', { name: 'Select all shown documents' }).check()
  await page.getByRole('button', { name: 'Delete' }).click()
  const dialog = page.getByRole('alertdialog')
  await dialog.getByRole('button', { name: 'Delete 2 documents' }).click()
  await expect(dialog.getByRole('alert')).toContainText('1 of 2 deleted, then: database is locked')
  await expect(dialog).toContainText('stuck.pdf and every value')
  await page.unroute(`**/api/documents/${stuck}`)
  await dialog.getByRole('button', { name: 'Delete document' }).click()
  await expect(page.getByText('No documents yet')).toBeVisible()
})

test('a server that goes away leaves the page up and says so', async ({ page, request }) => {
  await addReceipt(request, 'stays.pdf')
  await page.goto('/documents')
  await expect(page.getByRole('row', { name: /stays\.pdf/ })).toBeVisible()
  await page.route('**/api/**', (r) => r.abort())
  await page.reload()
  await expect(page.getByText('Server not reachable')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText('Could not load documents: the server cannot be reached')).toBeVisible()
  await page.unroute('**/api/**')
  await expect(page.getByText('Worker running')).toBeVisible({ timeout: 15_000 }) // noticed without a reload
})

test('a page file that is gone after an upgrade offers a reload instead of a white page', async ({ page }) => {
  await page.route('**/assets/Settings-*.js', (r) => r.abort())
  await page.goto('/')
  await page.getByRole('link', { name: 'Settings' }).click()
  await expect(page.getByRole('alert')).toContainText('This page could not be shown')
  await expect(page.getByRole('button', { name: 'Reload' })).toBeVisible()
  await page.getByRole('link', { name: 'Overview' }).click()
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible()
})

test('schema editor: rules follow a renamed field, mistakes are named before saving', async ({ page, request }) => {
  await request.delete('/api/schemas/strict')
  await page.goto('/schemas/new')
  await page.getByRole('textbox', { name: 'Name', exact: false }).first().fill('strict')
  await expect(page.getByText('Rules work on fields of the kind Amount or Count.')).toBeVisible()
  const add = page.getByRole('button', { name: 'Add field' })
  for (const [i, n] of ['net', 'vat', 'gross'].entries()) {
    if (i) await add.click()
    await page.getByRole('textbox', { name: `Field ${i + 1} name` }).fill(n)
    await page.getByRole('combobox', { name: `Field ${i + 1} kind` }).selectOption('amount')
  }
  await page.getByRole('button', { name: 'Terms add up to a total' }).click()
  await page.getByRole('button', { name: 'Save schema' }).click()
  await expect(page.getByText('Rule 1 is not complete.')).toBeVisible()
  const terms = page.getByRole('group', { name: 'Terms' })
  await terms.getByRole('button', { name: 'net' }).click()
  await terms.getByRole('button', { name: 'vat' }).click()
  await page.getByRole('combobox', { name: 'Equals' }).selectOption('gross')
  await page.getByRole('textbox', { name: 'Field 3 name' }).press('End')
  await page.keyboard.type('_total')
  await expect(page.getByText('net + vat = gross_total')).toBeVisible()

  // JSON that parses but is not a schema is refused in words
  await page.getByRole('tab', { name: 'JSON' }).click()
  const good = await page.getByRole('textbox', { name: /Schema JSON/ }).inputValue()
  for (const bad of ['{"fields": "total"}', '[]', '{"fields": [{"name": "a"}], "rules": [{"type": "add", "terms": "a"}]}']) {
    await page.getByRole('textbox', { name: /Schema JSON/ }).fill(bad)
    await page.getByRole('tab', { name: 'Editor' }).click()
    await expect(page.getByRole('alert')).toContainText(/must be/)
  }
  await page.getByRole('textbox', { name: /Schema JSON/ }).fill(good)
  await page.getByRole('button', { name: 'Save schema' }).click()
  await expect(page).toHaveURL(/\/schemas\/strict$/)

  // a second schema of the same name does not replace the first
  await page.goto('/schemas/new?from=receipt')
  await page.getByRole('textbox', { name: 'Name', exact: false }).first().fill('strict')
  await page.getByRole('button', { name: 'Save schema' }).click()
  await expect(page.getByRole('alert')).toContainText("already a schema named 'strict'")
  await request.delete('/api/schemas/strict')
})
