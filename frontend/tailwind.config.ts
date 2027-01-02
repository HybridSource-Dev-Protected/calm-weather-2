import type { Config } from 'tailwindcss';

const config: Config = {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: {
          DEFAULT: '#0a0e17',
          card: '#131927',
          accent: '#1a2235',
          hover: '#1e2a3a',
        },
        border: {
          DEFAULT: '#1e2a3a',
          subtle: '#263347',
        },
        text: {
          DEFAULT: '#f3f4f6',
          secondary: '#9ca3af',
          muted: '#6b7280',
        },
        blue: {
          accent: '#3b82f6',
        },
        risk: {
          extreme: '#7f1d1d',
          'extreme-text': '#ffffff',
          high: '#dc2626',
          'high-text': '#ffffff',
          moderate: '#f97316',
          'moderate-text': '#ffffff',
          low: '#eab308',
          'low-text': '#111111',
          'very-low': '#166534',
          'very-low-text': '#ffffff',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', 'sans-serif'],
      },
      animation: {
        'pulse-slow': 'pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite',
        'slide-up': 'slideUp 0.3s ease-out',
        'fade-in': 'fadeIn 0.2s ease-out',
        'glow-pulse': 'glowPulse 2s ease-in-out infinite',
      },
      keyframes: {
        slideUp: {
          '0%': { transform: 'translateY(100%)', opacity: '0' },
          '100%': { transform: 'translateY(0)', opacity: '1' },
        },
        fadeIn: {
          '0%': { opacity: '0' },
          '100%': { opacity: '1' },
        },
        glowPulse: {
          '0%, 100%': { opacity: '1' },
          '50%': { opacity: '0.6' },
        },
      },
      boxShadow: {
        'risk-extreme': '0 0 20px rgba(127,29,29,0.5), 0 0 40px rgba(127,29,29,0.2)',
        'risk-high':    '0 0 16px rgba(220,38,38,0.4), 0 0 32px rgba(220,38,38,0.15)',
        'risk-moderate':'0 0 16px rgba(249,115,22,0.35)',
        'risk-low':     '0 0 12px rgba(234,179,8,0.3)',
        'glow-blue':    '0 0 16px rgba(59,130,246,0.4)',
      },
    },
  },
  plugins: [require('daisyui')],
  daisyui: {
    themes: [
      {
        'calm-dark': {
          'primary':           '#3b82f6',
          'primary-content':   '#ffffff',
          'secondary':         '#1d4ed8',
          'secondary-content': '#ffffff',
          'accent':            '#f97316',
          'accent-content':    '#ffffff',
          'neutral':           '#1a2235',
          'neutral-content':   '#9ca3af',
          'base-100':          '#0a0e17',
          'base-200':          '#131927',
          'base-300':          '#1e2a3a',
          'base-content':      '#f3f4f6',
          'info':              '#60a5fa',
          'info-content':      '#ffffff',
          'success':           '#4ade80',
          'success-content':   '#052e16',
          'warning':           '#eab308',
          'warning-content':   '#111111',
          'error':             '#ef4444',
          'error-content':     '#ffffff',
        },
      },
    ],
    darkTheme: 'calm-dark',
    base: true,
    styled: true,
    utils: true,
    logs: false,
  },
};

export default config;
