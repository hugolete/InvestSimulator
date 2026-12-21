// Same palette as the web app (frontend/src/index.css). Dark theme only.
export const colors = {
  bgMain: '#0b0f19',
  bgCard: '#131b2e',
  bgPressed: '#1a233d',
  border: '#1e293b',
  inputBorder: '#2a3a5e',
  text: '#f8fafc',
  textMuted: '#94a3b8',
  textDim: '#64748b',
  green: '#00c853',
  red: '#ff3d00',
  blue: '#2962ff',
  cyan: '#38bdf8',
  orange: '#ff9800',
} as const;

export const spacing = { xs: 4, sm: 8, md: 16, lg: 24, xl: 32 } as const;

export const radius = { sm: 8, md: 12, lg: 16 } as const;

// On Android a custom font can't be combined with fontWeight: each weight is its own family.
export const fonts = {
  regular: 'Inter_400Regular',
  semiBold: 'Inter_600SemiBold',
  bold: 'Inter_700Bold',
  mono: 'JetBrainsMono_400Regular',
  monoBold: 'JetBrainsMono_700Bold',
} as const;
