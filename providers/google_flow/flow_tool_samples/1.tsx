import React, { useState, useRef, useEffect } from 'react';
export const SectionLabel: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="flex items-center px-1">
    <span className="text-[10px] font-bold text-white/30 tracking-[0.5px] uppercase">
      {children}
    </span>
  </div>
);
export const PillButton: React.FC<{
  icon?: React.ReactNode; 
  children: React.ReactNode;
  variant?: 'filled' | 'outline' | 'solid'; 
  onClick?: () => void;
  disabled?: boolean;
  className?: string;
}> = ({ icon, children, variant = 'filled', onClick, disabled, className = '' }) => {
  const base = 'flex items-center gap-[6px] justify-center w-full h-[36px] rounded-xl font-semibold tracking-[0.1px] transition-all cursor-pointer disabled:opacity-20 disabled:cursor-not-allowed';
  const variants: Record<string, string> = {
    filled: 'bg-[#333] hover:bg-[#444] active:bg-[#222] text-white text-[11px] select-none border border-white/5',
    outline: 'border border-[#595959] hover:bg-white/5 active:bg-white/10 text-[11px] text-white select-none backdrop-blur-md',
    solid: 'bg-white hover:bg-gray-200 active:bg-gray-300 text-black text-[12px] select-none',
  };
  return (
    <button className={`${base} ${variants[variant]} ${className}`} onClick={onClick} disabled={disabled}>
      {icon}
      <span className="truncate">{children}</span>
    </button>
  );
};
export const FieldDropdown: React.FC<{
  label: string; value: string; options: string[];
  onChange: (val: string) => void; className?: string;
  compact?: boolean;
}> = ({ label, value, options, onChange, className = '', compact = false }) => {
  const [isOpen, setIsOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const handle = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setIsOpen(false); };
    document.addEventListener('mousedown', handle);
    return () => document.removeEventListener('mousedown', handle);
  }, []);
  return (
    <div ref={ref} className={`relative flex-1 min-w-0 ${className}`}>
      <button type="button" onClick={() => setIsOpen(!isOpen)}
        className={`w-full text-left border border-[#595959] hover:border-[#7a7a7a] transition-colors rounded-xl flex flex-col gap-0 justify-center h-[42px] px-2.5 select-none focus:outline-none bg-white/5 overflow-hidden ${compact ? 'items-center' : ''}`}>
        {!compact && <p className="text-[9px] font-bold text-white/20 tracking-[0.2px] uppercase truncate">{label}</p>}
        <div className="flex items-center justify-between w-full">
          <span className="text-[11px] font-medium text-white tracking-[0.1px] truncate">{value}</span>
          {!compact && <span className={`material-symbols-outlined text-[14px] text-white/20 transition-transform ${isOpen ? 'rotate-180' : ''}`}>expand_more</span>}
        </div>
      </button>
      {isOpen && (
        <div className="absolute z-50 top-[calc(100%+4px)] right-0 w-48 md:w-full bg-[#1a1a1a] border border-[#595959] rounded-xl overflow-hidden shadow-2xl animate-dropdown origin-top">
          <div className="max-h-40 overflow-y-auto dark-scrollbar">
            {options.map((opt) => (
              <button key={opt} type="button"
                className={`w-full text-left px-3 py-2 text-[11px] font-medium tracking-[0.1px] hover:bg-white/10 transition-colors ${value === opt || (opt.includes(value) && value.length > 2) ? 'bg-white/10 text-white' : 'text-white/60'}`}
                onClick={() => { onChange(opt); setIsOpen(false); }}>
                {opt}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
export const DragNumberField: React.FC<{
  label: string; value: number; min?: number; max?: number;
  step?: number; suffix?: string; onChange: (val: number) => void; className?: string;
}> = ({ label, value, min = 0, max = 999, step = 1, suffix = '', onChange, className = '' }) => {
  const [isEditing, setIsEditing] = useState(false);
  const [editValue, setEditValue] = useState(String(value));
  const inputRef = useRef<HTMLInputElement>(null);
  const dragRef = useRef<{ startY: number; startVal: number; moved: boolean } | null>(null);
  useEffect(() => { setEditValue(String(value)); }, [value]);
  const commitEdit = (raw: string) => {
    const parsed = parseInt(raw);
    if (!isNaN(parsed)) onChange(Math.min(max, Math.max(min, parsed)));
    setIsEditing(false);
  };
  const handleMouseDown = (e: React.MouseEvent) => {
    if (isEditing) return;
    e.preventDefault();
    dragRef.current = { startY: e.clientY, startVal: value, moved: false };
    const handleMouseMove = (ev: MouseEvent) => {
      if (!dragRef.current) return;
      if (Math.abs(ev.clientY - dragRef.current.startY) > 3) dragRef.current.moved = true;
      if (dragRef.current.moved) {
        const delta = dragRef.current.startY - ev.clientY;
        const newVal = Math.round(dragRef.current.startVal + delta * step);
        onChange(Math.min(max, Math.max(min, newVal)));
        document.body.style.cursor = 'ns-resize';
      }
    };
    const handleMouseUp = () => {
      const wasDrag = dragRef.current?.moved;
      dragRef.current = null;
      document.removeEventListener('mousemove', handleMouseMove);
      document.removeEventListener('mouseup', handleMouseUp);
      document.body.style.cursor = '';
      if (!wasDrag) {
        setIsEditing(true);
        setTimeout(() => inputRef.current?.select(), 0);
      }
    };
    document.addEventListener('mousemove', handleMouseMove);
    document.addEventListener('mouseup', handleMouseUp);
  };
  return (
    <div className={`border border-[#595959] hover:border-[#7a7a7a] rounded-xl flex flex-col gap-0 justify-center h-[42px] px-2.5 select-none transition-colors bg-white/5 ${isEditing ? '' : 'cursor-ns-resize'} ${className}`}
      onMouseDown={handleMouseDown}>
      <p className="text-[9px] font-bold text-white/20 tracking-[0.2px] uppercase truncate">{label}</p>
      <div className="flex items-center justify-between">
        {isEditing ? (
          <input ref={inputRef} type="text" value={editValue}
            onChange={(e) => setEditValue(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') commitEdit(editValue); if (e.key === 'Escape') setIsEditing(false); }}
            onBlur={() => commitEdit(editValue)}
            className="bg-transparent text-[11px] font-medium text-white tracking-[0.1px] outline-none w-full border-none p-0 m-0" autoFocus />
        ) : (
          <div className="flex items-center justify-between w-full">
            <span className="text-[11px] font-medium text-white tracking-[0.1px]">{value}{suffix}</span>
            <span className="material-symbols-outlined text-[14px] text-white/10">unfold_more</span>
          </div>
        )}
      </div>
    </div>
  );
};
export const ChoiceGroup: React.FC<{
  label?: string;
  value: number;
  options: number[];
  onChange: (val: any) => void;
  className?: string;
}> = ({ label, value, options, onChange, className = '' }) => {
  return (
    <div className={`flex flex-col ${label ? 'gap-1' : 'gap-0'} ${className}`}>
      {label && <p className="text-[9px] font-bold text-white/20 tracking-[0.2px] uppercase px-1">{label}</p>}
      <div className="flex bg-white/5 border border-[#595959] rounded-xl p-0.5 h-full items-center">
        {options.map(opt => (
          <button
            key={opt}
            type="button"
            onClick={() => onChange(opt)}
            className={`flex-1 h-[32px] rounded-[9px] text-[10px] font-bold transition-all select-none ${
              value === opt 
                ? 'bg-white/15 text-white shadow-sm border border-white/10' 
                : 'text-white/30 hover:text-white/50 border border-transparent'
            }`}
          >
            {opt}s
          </button>
        ))}
      </div>
    </div>
  );
};