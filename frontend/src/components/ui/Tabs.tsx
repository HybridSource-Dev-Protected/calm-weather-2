import React from 'react';
import { clsx } from 'clsx';

interface Tab {
  id: string;
  label: string;
  count?: number;
}

interface TabsProps {
  tabs: Tab[];
  active: string;
  onChange: (id: string) => void;
  className?: string;
  /** 'boxed' renders pill-shaped tabs; 'bordered' renders underline tabs (default) */
  style?: 'boxed' | 'bordered';
}

export function Tabs({ tabs, active, onChange, className, style = 'bordered' }: TabsProps) {
  if (style === 'boxed') {
    return (
      <div className={clsx('tabs tabs-boxed bg-base-300/50 p-1 rounded-xl gap-0.5', className)}>
        {tabs.map((tab) => (
          <button
            key={tab.id}
            role="tab"
            onClick={() => onChange(tab.id)}
            className={clsx(
              'tab gap-1.5 rounded-lg text-sm font-medium transition-all duration-150',
              active === tab.id
                ? 'tab-active !bg-primary !text-primary-content font-semibold shadow'
                : 'text-base-content/60 hover:text-base-content'
            )}
          >
            {tab.label}
            {tab.count !== undefined && tab.count > 0 && (
              <span
                className={clsx(
                  'badge badge-sm font-bold',
                  active === tab.id ? 'badge-primary-content bg-white/20 text-white' : 'badge-neutral'
                )}
              >
                {tab.count > 99 ? '99+' : tab.count}
              </span>
            )}
          </button>
        ))}
      </div>
    );
  }

  // Default: bordered underline style
  return (
    <div className={clsx('tabs tabs-bordered border-b border-base-300', className)}>
      {tabs.map((tab) => (
        <button
          key={tab.id}
          role="tab"
          onClick={() => onChange(tab.id)}
          className={clsx(
            'tab gap-1.5 text-sm font-medium transition-all duration-150 whitespace-nowrap',
            active === tab.id
              ? 'tab-active text-primary border-primary font-semibold'
              : 'text-base-content/50 hover:text-base-content'
          )}
        >
          {tab.label}
          {tab.count !== undefined && tab.count > 0 && (
            <span
              className={clsx(
                'badge badge-sm font-bold',
                active === tab.id ? 'badge-primary' : 'badge-neutral'
              )}
            >
              {tab.count > 99 ? '99+' : tab.count}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}
