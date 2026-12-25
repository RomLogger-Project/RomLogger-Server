// Loads the texts first, then the application: every other module may read them while loading.
import { chosenLanguage, detectLanguage, loadLanguage } from '@/shared/i18n'

const language = chosenLanguage() ?? detectLanguage(navigator.languages)
document.documentElement.lang = language
void loadLanguage(language).then(() => import('@/start'))
