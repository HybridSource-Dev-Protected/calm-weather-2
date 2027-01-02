import React from 'react';
import { clsx } from 'clsx';

interface CardProps {
  children: React.ReactNode;
  className?: string;
  padding?: 'none' | 'sm' | 'md' | 'lg';
  hoverable?: boolean;
  onClick?: () => void;
}

export function Card({ children, className, padding = 'md', hoverable = false, onClick }: CardProps) {
  const paddingClasses = {
    none: '',
    sm:   'p-3',
    md:   'p-4',
    lg:   'p-6',
  };

  return (
    <div
      className={clsx(
        'card bg-base-200 border border-base-300',
        paddingClasses[padding],
        hoverable && 'cursor-pointer transition-all duration-200 hover:bg-neutral hover:border-base-content/10 hover:shadow-lg',
        className
      )}
      onClick={onClick}
    >
      {children}
    </div>
  );
}
