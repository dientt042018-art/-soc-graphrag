export type RegistryStatus = 'ACTIVE' | 'DISABLED';
export type RegistryRecord = {
  status: RegistryStatus;
  created_at: string;
  updated_at: string;
};

export type Environment = RegistryRecord & {
  environment_id: string;
  name: string;
  description: string | null;
};

export type Source = RegistryRecord & {
  source_id: string;
  environment_id: string;
  name: string;
  producer_hint: string | null;
  source_type_hint: string | null;
};

export type Client = RegistryRecord & {
  client_id: string;
  environment_id: string;
  name: string;
  client_type: string;
};

export type Binding = RegistryRecord & {
  binding_id: string;
  environment_id: string;
  source_id: string;
  client_id: string;
  external_source_id: string;
};

export type Registration = {
  name: string;
  producer_hint?: string;
  source_type_hint?: string;
  client_id: string;
  external_source_id: string;
};
