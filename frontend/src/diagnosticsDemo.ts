export const demoMetricTime = "2026-12-25 15:58:00";

function metric(
  name: string,
  value: string,
  unit: string,
  status: "ok" | "warn" | "error" = "ok",
) {
  return { name, value, unit, status };
}

export const demoMetricGroups = [
  {
    id: "kafka",
    name: "Kafka",
    icon: "M9 10V6m0 8v4m2-7 6-4m-6 6 6 4 M7 4a2 2 0 1 0 4 0 2 2 0 1 0-4 0 M7 20a2 2 0 1 0 4 0 2 2 0 1 0-4 0 M17 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0 M17 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0 M6 12a3 3 0 1 0 6 0 3 3 0 1 0-6 0",
    metrics: [
      metric("Messages In Rate", "1,247", "msg/s"),
      metric("Messages Out Rate", "2,891", "msg/s"),
      metric("Under Replicated Partitions", "0", "count"),
      metric("Offline Partitions", "0", "count"),
      metric("Active Controller Count", "1", "count"),
      metric("ISR Shrink Rate", "0.5", "rate"),
      metric("Request Handler Avg Idle", "98.2", "%"),
      metric("Network Processor Avg Idle", "87.4", "%"),
    ],
  },
  {
    id: "postgresql",
    name: "PostgreSQL",
    icon: "M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0",
    metrics: [
      metric("Connections", "142", "count"),
      metric("Max Connections", "200", "count", "warn"),
      metric("Dead Tuples", "12,450", "count"),
      metric("Cache Hit Ratio", "99.2", "%"),
      metric("Transaction Commit Rate", "847", "tx/s"),
      metric("Replication Lag", "0.3", "s"),
      metric("Table Size (total)", "42.7", "GB"),
    ],
  },
  {
    id: "redis",
    name: "Redis",
    icon: "M2 7l10-4 10 4-10 4z M2 12l10 4 10-4 M2 17l10 4 10-4",
    metrics: [
      metric("Connected Clients", "38", "count"),
      metric("Used Memory", "1.2", "GB"),
      metric("Keyspace Hits", "94.5", "%"),
      metric("Evicted Keys", "0", "count"),
      metric("Operations/sec", "12,847", "ops/s"),
    ],
  },
  {
    id: "system",
    name: "Система",
    icon: "M3 4h18v13H3z M12 17v4 M7 21h10 M6 11h3l2-4 2 7 2-3h3",
    metrics: [
      metric("CPU Usage", "42.5", "%"),
      metric("Memory Usage", "6.2", "GiB"),
      metric("Disk Read I/O", "128", "MB/s"),
      metric("Disk Write I/O", "64", "MB/s", "warn"),
      metric("Network In", "250", "Mbps"),
      metric("Network Out", "180", "Mbps"),
      metric("Load Average (1m)", "2.14", ""),
      metric("Uptime", "45", "дней"),
      metric("Open Files", "8,432", "count", "error"),
    ],
  },
  {
    id: "clickhouse",
    name: "ClickHouse",
    icon: "M4 4v16 M8 4v16 M12 4v16 M16 4v16 M20 11v3",
    metrics: [
      metric("Queries/sec", "342", "qps"),
      metric("Rows/sec", "2.4M", "rows/s"),
      metric("Memory Usage", "28.3", "GB"),
      metric("Merges Queue", "3", "count", "warn"),
      metric("Part Count", "1,247", "count"),
      metric("Disk Usage", "156.8", "GB"),
    ],
  },
];
