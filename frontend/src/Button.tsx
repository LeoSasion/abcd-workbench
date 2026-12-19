import { forwardRef } from 'react';
import SemiButton, { type ButtonProps } from '@douyinfe/semi-ui/lib/es/button';
import { IconRefresh } from '@douyinfe/semi-icons';
import { useDelayedLoading } from './useDelayedLoading';

// Block duplicate actions immediately; only long requests change the button's icon.
const Button = forwardRef<SemiButton, ButtonProps>((props, ref) => {
  const busy = Boolean(props.loading);
  const showProgress = useDelayedLoading(busy);

  return <SemiButton {...props} ref={ref} loading={false} disabled={props.disabled || busy}
    aria-label={props['aria-label'] ?? (props.icon && typeof props.children === 'string' ? props.children : undefined)}
    aria-busy={props['aria-busy'] ?? (busy || undefined)}
    icon={busy && showProgress ? <IconRefresh className="button-loading-icon" aria-hidden="true" /> : props.icon} />;
});
Button.displayName = 'Button';
export default Button;
