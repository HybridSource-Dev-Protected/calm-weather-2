import React from 'react';
import { clsx } from 'clsx';

interface SkeletonProps {
  variant?: 'line' | 'circle' | 'rect';
  width?: string | number;
  height?: string | number;
  className?: string;
}

export function Skeleton({ variant = 'line', width, height, className }: SkeletonProps) {
  const baseClasses = 'animate-pulse bg-base-300 rounded';

  const variantClasses = {
    line: 'h-4 rounded',
    circle: 'rounded-full',
    rect: 'rounded-lg',
  };

  const style: React.CSSProperties = {};
  if (width !== undefined) style.width = typeof width === 'number' ? `${width}px` : width;
  if (height !== undefined) style.height = typeof height === 'number' ? `${height}px` : height;

  if (variant === 'circle' && height === undefined && width !== undefined) {
    style.height = style.width;
  }

  return (
    <div
      className={clsx(baseClasses, variantClasses[variant], className)}
      style={style}
    />
  );
}

export function SkeletonCard() {
  return (
    <div className="bg-base-200 border border-base-300 rounded-xl p-4 space-y-3">
      <div className="flex items-start justify-between">
        <Skeleton variant="rect" width={80} height={24} />
        <Skeleton variant="line" width={60} />
      </div>
      <Skeleton variant="line" width="70%" />
      <Skeleton variant="line" width="50%" />
      <div className="flex gap-2 pt-1">
        <Skeleton variant="rect" width={60} height={28} />
        <Skeleton variant="rect" width={60} height={28} />
        <Skeleton variant="rect" width={60} height={28} />
        <Skeleton variant="rect" width={60} height={28} />
      </div>
    </div>
  );
}
