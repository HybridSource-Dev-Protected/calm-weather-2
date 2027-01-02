import React from 'react';
import { clsx } from 'clsx';
import type { RiskLevel } from '@/api/types';
import { RISK_CONFIG } from '@/utils/riskColors';

interface BadgeProps {
  children: React.ReactNode;
  risk?: RiskLevel;
  variant?: 'default' | 'outline' | 'solid';
  size?: 'sm' | 'md' | 'lg';
  className?: string;
}

export function Badge({ children, risk, variant = 'solid', size = 'sm', className }: BadgeProps) {
  const sizeClasses = {
    sm: 'badge-sm text-xs',
    md: 'badge-md text-sm',
    lg: 'badge-lg text-base',
  };

  if (risk) {
    const config = RISK_CONFIG[risk];
    const style =
      variant === 'outline'
        ? {
            color: config.bg,
            border: `1px solid ${config.bg}`,
            backgroundColor: `${config.bg}22`,
            boxShadow: `0 0 8px ${config.glow}`,
          }
        : {
            backgroundColor: config.bg,
            color: config.text,
            boxShadow: `0 0 10px ${config.glow}`,
            border: `1px solid ${config.border}`,
          };

    return (
      <span
        className={clsx('badge font-bold tracking-wide uppercase', sizeClasses[size], className)}
        style={style}
      >
        {children}
      </span>
    );
  }

  return (
    <span className={clsx('badge badge-neutral', sizeClasses[size], className)}>
      {children}
    </span>
  );
}
