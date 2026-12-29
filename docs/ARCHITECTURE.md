# Unstract Document Studio Architecture

Unstract Document Studio is a no-code platform that transforms unstructured documents into structured data using Large Language Models (LLMs). The platform allows business users to create document processing workflows without writing code, while providing the scalability and security needed for enterprise deployments.

## Architectural Principles

### 1. No-Code First: Democratizing Document Processing

The platform is designed around the principle that business users should be able to create sophisticated document processing workflows without technical expertise. This philosophy drives two key user interfaces:

```mermaid
graph LR
    subgraph "User Experience"
        PS[Prompt Studio<br/>Visual Laboratory]
        WS[Workflow Studio<br/>Production Pipelines]
    end
    
    subgraph "Three-Step Workflow"
        D[📄 Documents] --> PE[🧪 Prompt Engineering]
        PE --> AD[🚀 API/ETL Deployment]
    end
    
    PS --> PE
    WS --> AD
    
    style PS fill:#f0f8ff,color:#333333
    style WS fill:#f5f8f5,color:#333333
    style D fill:#fdf5e6,color:#333333
    style PE fill:#f8f5f8,color:#333333
    style AD fill:#fdf2f2,color:#333333
```

**Prompt Studio** serves as a visual laboratory where users experiment with and refine AI prompts. Rather than writing code, users upload sample documents, craft natural language prompts, and immediately see results. The studio provides real-time feedback, allowing users to iterate on their prompts until they achieve the desired extraction accuracy.

**Workflow Studio** transforms individual prompts into production-ready pipelines. Users drag and drop components to create workflows that can process thousands of documents, route data to different destinations, and handle error scenarios—all without writing a single line of code.

### 2. Security Through Best Practices: Zero Trust

Document processing often involves sensitive data, requiring a security model that assumes both external threats and internal component failures. Document Studio implements defense in depth through multiple security best practices:

```mermaid
graph TB
    subgraph "Security Best Practices"
        MT[Encryption at Rest<br/>In-memory Data Processing]
    end
    
    MT --> |Persistence Level| DE[(Database)]
    
    style MT fill:#fdf0f0,color:#333333
```

**In-memory Data Processing** ensures that sensitive data is not persisted permanently anywhere in the system, and is only accessible for a limited time after the processing is complete. Coupled with encryption at rest for connector credentials, your data is safely handled.

### 3. Scalable Microservices: Growing Without Growing Pains

```mermaid
graph LR
    subgraph "Scalability Principles"
        SI[Optimum Microservices]
        AP[Async Processing]
        CF[Container Native]
    end
    
    SI --> HS[Horizontal Scaling]
    AP --> MQ[Message Queuing]
    CF --> K8s[Kubernetes Ready]
    
    style SI fill:#f0f8f0,color:#333333
    style AP fill:#f5f8f2,color:#333333
    style CF fill:#f8faf5,color:#333333
```

The platform is designed to scale from a single-user development environment to enterprise deployments processing millions of documents through a microservices architecture where each service has a single, well-defined responsibility.

## System Architecture: From 30,000 Feet

Document Studio's architecture can be understood as three distinct layers, each serving a specific purpose in the document processing pipeline:

```mermaid
graph TB
    subgraph APP["Application Layer"]
        FE[React Frontend<br/>Prompt & Workflow Studios]
        BE[Django Backend<br/>Multi-tenant API]
        PS[Platform Service<br/>Connector Auth & Usage Tracking]
        WK[Workers<br/>PG Queue Consumers & Executor]
        X2[X2Text Service<br/>Document Conversion]
    end
    
    subgraph PER["Persistence Layer"]
        PG[(PostgreSQL<br/>Metadata, Embedding vectors<br/>& Task Queue)]
        RD[(Redis<br/>Cache, Sessions & Log Streaming)]
        MN[(MinIO<br/>File Storage)]
    end
    
    subgraph EXT["External Integrations Layer"]
        LLM[LLM Providers<br/>OpenAI, Anthropic, Azure, Vertex AI]
        VDB[Vector DB Providers<br/>Qdrant, Weaviate, Pinecone, Milvus]
        EMB[Embeddings Providers<br/>OpenAI, Azure, VertexAI, Bedrock]
        ETL[ETL Source/Destination Connectors<br/>S3, Google Drive, Snowflake, BigQuery]
    end

    APP <--> PER
    APP --> EXT
    
    style LLM fill:#f2f6fd,color:#333333
    style VDB fill:#f2f6fd,color:#333333
    style EMB fill:#f2f6fd,color:#333333
    style ETL fill:#f2f6fd,color:#333333
    style FE fill:#fdf8f0,color:#333333
    style BE fill:#f8f5f8,color:#333333
    style PS fill:#f8f5f8,color:#333333
    style WK fill:#f8f5f8,color:#333333
    style X2 fill:#f8f5f8,color:#333333
    style PG fill:#f5f8f5,color:#333333
    style RD fill:#f5f8f5,color:#333333
    style MN fill:#f5f8f5,color:#333333
```

### Understanding the Three Layers

**The External Integrations Layer** represents the rich ecosystem of AI and data services that Document Studio integrates with. Rather than building its own LLMs or vector databases, Document Studio acts as an intelligent orchestrator, allowing users to leverage best-in-class services while abstracting away the complexity of direct integration.

**The Application Layer** houses the core platform services. This is where business logic lives, where user interfaces run, and where the coordination of document processing workflows occurs. Each service in this layer has a specific responsibility and communicates with others through well-defined APIs.

**The Persistence Layer** provides the foundational data services that every application needs: persistent storage, caching, task queuing (in PostgreSQL), and file management. These services are shared across all application services and provide the reliability and performance characteristics needed for production deployment.

## Service Architecture: Each Component's Role

Document Studio's microservices architecture divides responsibilities clearly, with each service handling a specific aspect of the document processing pipeline:

```mermaid
graph TB
    subgraph "Service Responsibilities"
        direction TB
        
        FES[Frontend Service<br/>React 18 + Ant Design<br/>Port: 3000/80]
        BES[Backend Service<br/>Django 4.2 + DRF<br/>Port: 8000]
        PLS[Platform Service<br/>Flask<br/>Port: 3001]
        WKS[Workers<br/>PG Queue Consumers<br/>Orchestration & Executor]
        X2S[X2Text Service<br/>Flask<br/>Document Conversion]
    end
    
    FES -->|REST API| BES
    BES -->|REST API| PLS
    BES -->|PG Queue| WKS
    WKS -->|REST API| PLS & X2S
    WKS -->|Internal API| BES
    BES -->|REST API| X2S
    
    style FES fill:#fdf8f0,color:#333333
    style BES fill:#f2f6fd,color:#333333
    style PLS fill:#f8f5f8,color:#333333
    style WKS fill:#faf2f5,color:#333333
    style X2S fill:#f0f8f2,color:#333333
```

### Frontend Service
**Built with React 18 + Ant Design**  
**Ports**: 3000 (development), 80 (production via NGINX)

The Frontend service provides two main environments through a Single Page Application:
- **Prompt Studio**: Interactive development environment for AI prompts with real-time validation
- **Workflow Studio**: Drag-and-drop interface for creating production workflows

### Backend Service  
**Built with Django 4.2 + Django REST Framework**  
**Port**: 8000

The Backend service exposes the public API to interface with the platform:
- **Multi-tenant API** for dynamic resources management
- **Workflow Management** with dependency tracking and error handling
- **Authentication and Authorization** supporting OAuth2 and internal auth
- **Async Task Coordination** by enqueuing work onto PostgreSQL-backed queues (`pg_queue`) that the workers drain

### Platform Service
**Built with Flask**  
**Port**: 3001

Acts as a controlled gateway for custom tools providing core services in the platform like connector authentication and usage tracking. This abstraction allows platform evolution without breaking existing tools.

### Workers
**Built with Python** (`workers/`, image `worker-unified`)

Runs all asynchronous work. Most workers are `pg-queue-consumer` processes that claim messages from a PostgreSQL table (`pg_queue_message`) with `SELECT ... FOR UPDATE SKIP LOCKED`, and call the backend's internal API instead of using the Django ORM:

- **Orchestrators**: Start API deployment and ETL/task pipeline executions and fan files out into batches
- **File Processing & Callback**: Process each batch, then finalise the execution once every batch is done
- **Executor**: Runs LLM extraction, indexing and prompt runs for the Structure Tool and Prompt Studio. It replaced the former Prompt Service
- **Scheduler & Reaper**: A single elected reaper fires due schedules and recovers stranded work
- **Log streaming**: Drains execution logs from Redis to the UI and persists them to the database

### X2Text Service
**Built with Flask**

Handles document format conversion to raw text by integrating with text extractors including LLMWhisperer, Unstructured.io, etc enabling independent scaling and failure isolation for this computationally expensive operation.

## Data Architecture: Where Information Lives and Flows

Document Studio's data architecture employs different storage systems optimized for specific use cases:

```mermaid
graph TB
    subgraph "Data Storage Systems"
        subgraph "PostgreSQL - Transactional Data & Task Queue"
            MD[Metadata Storage]
            VE[Embedding Vectors]
            TQ[Task Queue<br/>pg_queue_message]
        end
        
        subgraph "Redis - Fast Access Cache"
            SM[Session Management]
            LS[Log Streaming]
            AC[Application Cache]
            RL[Rate Limiting]
        end
        
        subgraph "MinIO/S3 - Object Storage"
            DS[Document Store]
        end
    end
    
    MD --> |Permanent Data| Security[Multi-tenancy]
    VE --> |Search| Semantic[Semantic Search]
    TQ --> |Processing| Async[Async Workflows]
    DS --> |Execution Data| File[File Storage]
    
    style VE fill:#f5f8f5,color:#333333
    style MD fill:#f5f8f5,color:#333333
    style SM fill:#fdf8f0,color:#333333
    style LS fill:#fdf8f0,color:#333333
    style AC fill:#fdf8f0,color:#333333
    style RL fill:#fdf8f0,color:#333333
    style TQ fill:#f2f6fd,color:#333333
    style DS fill:#f8f5f8,color:#333333
```

### Database Design: PostgreSQL as the Foundation
**Primary Database**: PostgreSQL 14+ with pgvector extension

- **Schema-Based Multi-tenancy**: Multi-tenant schema where each tenant is represented by an organization
- **Vector Storage with pgvector**: Document embeddings stored alongside relational data
- **Migration Strategy**: Django manages schema evolution across all tenant schemas

### Task Queuing: Orchestrating Async Work
**Transport**: PostgreSQL (`pg_queue_message`), claimed with `SELECT ... FOR UPDATE SKIP LOCKED`  
**Task Processor**: `pg-queue-consumer` workers

There is no separate message broker. Each queue is a set of rows in PostgreSQL, and each workload type has its own queues and consumer, so they scale independently. Several queue names keep their old `celery` prefix:
- **`celery_api_deployments`**: API Deployment executions
- **`celery`**: Scheduled and manual ETL/task pipeline runs
- **`file_processing`, `api_file_processing`**: File batches for pipelines and API deployments
- **`*_callback`**: Finalising an execution once all its batches are done
- **`celery_executor_*`**: LLM extraction, indexing and Prompt Studio runs, executed by the executor worker

Execution logs do not use these queues. They stream through Redis (see below). See [`workers/queue_backend/pg_queue/README.md`](../workers/queue_backend/pg_queue/README.md) for the full queue and configuration reference.

### Caching & Sessions: Redis for Speed
Redis serves multiple performance-critical roles:
- **Session Management** with automatic expiration
- **Real-time Log Streaming**: execution logs are published to a Redis list and pushed to the UI over Socket.IO
- **Application Caching** for frequently accessed data
- **Rate Limiting** across multiple instances

### File Storage: S3-Compatible Object Storage
**Default**: MinIO (S3-compatible)  
**Abstraction**: Unified filesystem interface via `fsspec`

- **Tenant Isolation** through path prefixes
- **Storage Provider Flexibility** supporting various backends
- **Performance Optimization** with pre-signed URLs
- **Backup and Versioning** leveraging provider capabilities

## Integration Architecture: Connecting to the AI Ecosystem

Document Studio provides unified abstraction layers for integrating with AI and data services.

### LLM Provider Integration

The LLM integration layer is designed with provider agnosticism at its core—workflows can switch between providers without code changes, enabling cost optimization and failover strategies. The SDK abstracts provider-specific APIs, token limits, and response formats into a unified interface that handles retries, rate limiting, and error normalization transparently.

```mermaid
graph TB
    subgraph "LLM Integration"
        UI[Unified LLM API in SDK]
        SS[Single Pass/Summarization*]
        CH[Challenger*]
        CO[Cost Optimization]
        UA[Usage Analytics]
    end
    
    subgraph "Supported Providers"
        OAI[OpenAI<br/>GPT-3.5/4]
        ANT[Anthropic<br/>Claude]
        AZ[Azure<br/>OpenAI]
        VX[Vertex AI]
        BD[Bedrock]
        OL[Ollama<br/>Local]
    end
    
    UI --> OAI & ANT & AZ & VX & BD & OL
    SS --> |Extraction| Tokens[Optimal Tokens]
    CH --> |Evaluation| Eval[LLM Judge]
    CO --> |Cost tracking| Savings[Spend Visibility]
    UA --> |Monitoring| Insights[Performance Metrics]
    
    style UI fill:#f2f6fd,color:#333333
    style SS fill:#f5f8f5,color:#333333
    style CH fill:#f5f8f5,color:#333333
    style CO fill:#fdf8f0,color:#333333
    style UA fill:#fdf5f5,color:#333333
```

** *Single Pass/Summarization* and *Challenger* are Enterprise only features.


### Vector Database Integration

The vector database layer prioritizes flexibility in deployment scenarios—from pgvector for simple deployments to dedicated vector databases for high-scale operations. The design emphasizes efficient chunking strategies, smart embedding caching to reduce API costs, and hybrid search capabilities that combine semantic understanding with keyword precision for optimal document retrieval.

```mermaid
graph LR
    subgraph "Vector Capabilities"
        MP[Unified VectorDB API<br/>in SDK]
        SD[Semantic Document<br/>Processing]
        CR[Context Retrieval<br/>for RAG]
        HS[Hybrid Search<br/>Keyword + Vector]
    end
    
    subgraph "Providers"
        QD[Qdrant]
        WV[Weaviate]
        PC[Pinecone]
        PG[pgvector]
        MV[Milvus]
    end
    
    MP --> QD & WV & PC & PG & MV
    
    style MP fill:#f8f5f8,color:#333333
    style SD fill:#faf2f5,color:#333333
    style CR fill:#faf0f5,color:#333333
    style HS fill:#fdf2f0,color:#333333
```

### ETL Connector Integration

The connector architecture follows a plugin-based design where each connector implements a standard interface, allowing new integrations without core platform changes. Security is paramount—credentials are encrypted at rest, authentication tokens are refreshed automatically, and all data transfers use secure protocols with audit logging for compliance requirements.

```mermaid
graph TB
    subgraph "Connector Types"
        FC[Filesystem<br/>S3, GCS, Azure]
        DC[Database<br/>PostgreSQL, MySQL, Snowflake, Redshift, BigQuery, MariaDB, OracleDB]
        AC[API<br/>REST]
    end
    
    subgraph "Capabilities"
        AF[Authentication<br/>Flexibility]
        DT[Data<br/>Transformation]
        EH[Error<br/>Handling]
    end
    
    FC & DC & AC --> AF & DT & EH
    
    style FC fill:#f5f8f5,color:#333333
    style DC fill:#f2f6fd,color:#333333
    style AC fill:#fdf8f0,color:#333333
    style AF fill:#f8f5f8,color:#333333
    style DT fill:#faf2f5,color:#333333
    style EH fill:#fdf5f5,color:#333333
```
