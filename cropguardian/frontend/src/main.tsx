import './lib/zodConfig' // first: keeps Zod from probing eval under the strict CSP (D-027)
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './app/App'
import { initI18n, setDocumentLocale } from './i18n'
import { getPrefs } from './lib/uiPrefs'
import './styles/index.css'

// the saved language (Bangla when none is saved), so text and <html lang> agree after a reload
const { locale } = getPrefs()
initI18n(locale)
setDocumentLocale(locale)

const root = document.getElementById('root')
if (!root) throw new Error('#root element missing')
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
