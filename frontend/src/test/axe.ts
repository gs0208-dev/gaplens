import axe from 'axe-core'
import { expect } from 'vitest'

// Menus and tooltips render in a portal at the end of <body>, outside the page landmarks, as every
// floating layer does. They are checked by every rule except the one about landmarks.
const PORTAL = '[data-radix-popper-content-wrapper]'

/**
 * Runs axe on the whole page, dialogs and menus included (they render outside the app root).
 * Contrast is off because jsdom does no layout; the token ratios are computed instead
 * (docs/design-system.md).
 */
export async function expectNoAxeViolations(): Promise<void> {
  const page = await axe.run(
    { include: [['body']], exclude: [[PORTAL]] },
    { rules: { 'color-contrast': { enabled: false } } },
  )
  const portals =
    document.querySelector(PORTAL) === null
      ? []
      : (
          await axe.run(
            { include: [[PORTAL]] },
            { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } },
          )
        ).violations
  const violations = [...page.violations, ...portals].map(
    (violation) =>
      `${violation.id}: ${violation.help} (${violation.nodes.map((node) => node.target.join(' ')).join(', ')})`,
  )
  expect(violations).toEqual([])
}
