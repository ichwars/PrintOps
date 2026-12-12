import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react';

const interactive = 'button, a[href], input, select, textarea, [role="button"]';

export function useFilamentSlotCard(disabled = false) {
  const [isVisible, setIsVisible] = useState(false);
  const [placement, setPlacement] = useState<{ top: number; left: number; position: 'top' | 'bottom' } | null>(null);
  const triggerRef = useRef<HTMLDivElement>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const timeout = useRef<ReturnType<typeof setTimeout> | null>(null);
  const openMode = useRef<'hover' | 'touch' | 'keyboard' | null>(null);

  const cancelTimer = useCallback(() => {
    if (timeout.current !== null) {
      clearTimeout(timeout.current);
      timeout.current = null;
    }
  }, []);

  const dismiss = useCallback(() => {
    cancelTimer();
    openMode.current = null;
    setIsVisible(false);
  }, [cancelTimer]);

  function show(mode: NonNullable<typeof openMode.current>) {
    cancelTimer();
    if (openMode.current === mode) {
      dismiss();
      return;
    }
    openMode.current = mode;
    setIsVisible(true);
    if (mode === 'keyboard' && isVisible) cardRef.current?.focus();
  }

  function onMouseEnter() {
    if (disabled || window.matchMedia('(hover: none)').matches) return;
    cancelTimer();
    if (openMode.current === null) {
      timeout.current = setTimeout(() => {
        openMode.current = 'hover';
        setIsVisible(true);
      }, 80);
    }
  }

  function onMouseLeave() {
    cancelTimer();
    if (openMode.current === 'hover') timeout.current = setTimeout(dismiss, 100);
  }

  function onClick(event: MouseEvent<HTMLDivElement>) {
    const target = event.target as Element;
    const trigger = event.currentTarget;
    if (disabled || !trigger.contains(target) || target.closest(interactive) !== trigger) return;
    const pointer = event.nativeEvent as PointerEvent;
    if (pointer.pointerType === 'touch' || window.matchMedia('(hover: none)').matches) show('touch');
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (disabled || event.target !== event.currentTarget || (event.key !== 'Enter' && event.key !== ' ')) return;
    event.preventDefault();
    show('keyboard');
  }

  useEffect(() => cancelTimer, [cancelTimer]);

  useEffect(() => {
    if (!isVisible || disabled) return;
    if (openMode.current === 'keyboard') cardRef.current?.focus();
    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node;
      if (!triggerRef.current?.contains(target) && !cardRef.current?.contains(target)) dismiss();
    }
    function onEscape(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape') return;
      if (cardRef.current?.contains(document.activeElement)) triggerRef.current?.focus();
      dismiss();
    }
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onEscape);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onEscape);
    };
  }, [isVisible, disabled, dismiss]);

  useLayoutEffect(() => {
    if (!isVisible || disabled) return;
    function place() {
      const trigger = triggerRef.current?.getBoundingClientRect();
      const card = cardRef.current;
      if (!trigger || !card) return;
      const gap = 8;
      const above = trigger.top - 56;
      const below = window.innerHeight - trigger.bottom;
      const position = above < card.offsetHeight + gap && below > above ? 'bottom' : 'top';
      const edge = position === 'top' ? trigger.top - card.offsetHeight - gap : trigger.bottom + gap;
      const left = trigger.left + (trigger.width - card.offsetWidth) / 2;
      setPlacement({
        position,
        left: Math.max(gap, Math.min(left, window.innerWidth - card.offsetWidth - gap)),
        top: Math.max(gap, Math.min(edge, window.innerHeight - card.offsetHeight - gap)),
      });
    }
    place();
    const frame = requestAnimationFrame(place);
    window.addEventListener('scroll', place, true);
    window.addEventListener('resize', place);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('scroll', place, true);
      window.removeEventListener('resize', place);
    };
  }, [isVisible, disabled]);

  return {
    visible: isVisible && !disabled,
    placement,
    dismiss,
    triggerProps: {
      ref: triggerRef,
      role: disabled ? undefined : 'button',
      tabIndex: disabled ? undefined : 0,
      'aria-expanded': disabled ? undefined : isVisible,
      onMouseEnter,
      onMouseLeave,
      onClick,
      onKeyDown,
    },
    cardProps: {
      ref: cardRef,
      tabIndex: -1,
      onMouseEnter,
      onMouseLeave,
    },
  };
}
