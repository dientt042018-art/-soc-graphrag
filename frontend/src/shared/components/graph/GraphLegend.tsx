import { nodeColors } from './graphStyles';

export function GraphLegend() {
  return <ul className="kg-legend" aria-label="Chú giải đồ thị">
    {Object.entries(nodeColors).map(([name, color]) => (
      <li key={name}><span style={{ backgroundColor: color }} />{name === 'IPAddress' ? 'IP Address' : name}</li>
    ))}
  </ul>;
}
