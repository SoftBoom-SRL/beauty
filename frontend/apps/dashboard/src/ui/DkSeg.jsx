
export default function DkSeg({ options, value, onChange, style }) {
  return (
    <div className="dk-seg" style={style}>
      {options.map((o) => (
        <button key={o.value} className={value === o.value ? 'on' : ''} disabled={o.disabled} title={o.title} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}
