import type { ComponentProps } from 'react';

/** A browser-provided picker for controls that use the platform's selection UI. */
export function NativeSelect(props: ComponentProps<'select'>) {
  return <select {...props} />;
}
