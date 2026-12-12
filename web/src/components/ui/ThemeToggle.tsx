import { Moon, Sun } from 'lucide-react';
import { useTheme } from '../../context/ThemeContext';

export function ThemeToggle() {
  const { theme, toggleTheme } = useTheme();
  const isDark = theme === 'dark';

  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={isDark ? '切換為亮色主題' : '切換為暗色主題'}
      title={isDark ? '切換為亮色主題' : '切換為暗色主題'}
      className="h-8 w-8 rounded-md border border-border bg-surface-elevated hover:bg-surface-hover text-text-muted hover:text-text-main inline-flex items-center justify-center transition-colors"
    >
      {isDark ? <Sun className="w-4 h-4" aria-hidden="true" /> : <Moon className="w-4 h-4" aria-hidden="true" />}
    </button>
  );
}
