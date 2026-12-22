# sim-platform
In some cases the model and the simulation can be two disconnected processes. The environments where engineer builds the model and where the HPC computation runs have no automatic link between each other. Sim-Platform makes the model commit and the simulation job the same atomic operation — version controlled, traceable, and reproducible from a single interface on the engineer's local machine.

**Idea behind sim-platform:**       
Engineer works locally
- uploads model through sim-platform frontend
- model is uploaded to S3 storage
- model meta-data are versioned in GitLab with model_id set as a main identifier. 
- same model_id is stored in MongoDB for each job
- cluster pulls exactly model data having given model_id
- results are linked to that exact model_id
- anyone can reproduce the run from the model that can be easily identified. 

## Project goals:
- build **simulation operations platform**
### 1 — Model Management
Engineers upload a model files through a browser interface. Each upload creates automatically a GitLab commit of manifest file to `/models` directory — giving every model version a unique id, a timestamp, and an author and data are saved to MongoDB.

### 2 — Automated Model Check
After every model upload, model manifest file is pushed to GitLab. Engineer has an option to start model check manually. If the check is successful, model status is changed to READY and start of simulation is allowed. Otherwise another model revision has to be uploaded after fixing the bug. Start of simulation initiates git push of the job manifest file to GitLab `/jobs` directory and it automatically triggers provisioning of the HPC cluster on AWS from Jenkins pipeline. 
The result — passed or failed — is reported back to the platform. 

### 3 — Cloud Simulation on Demand
When an engineer starts a simulation, the platform automatically provisions an AWS ParallelCluster via Terraform, pulls the exact model version from S3 storage, runs simulation via Slurm, monitors progress in real time, and destroys the cluster when finished. The engineer never touches AWS directly to prepare or destroy computational resources.

### 4 — Results Storage and Traceability
After simulation completes, output files are downloaded to S3, key metrics are parsed and stored in MongoDB, and everything is linked back to the original model id. Result manifest file is pushed to GitLab directory `/results`. Six months later anyone can answer — which model version produced which result.

<img width="1814" height="818" alt="Screenshot from 2026-11-10 14-49-10" src="https://github.com/user-attachments/assets/09cee3c3-5071-41b7-8b3f-e145fddfbaea" />


## Deployment

You can run sim-platform in two places:

| Target | Use it for | Tooling |
|---|---|---|
| **Localhost** | Development and testing | Docker Compose |
| **AWS EKS** | Cloud deployment | Terraform + Ansible, run **manually** (option A) or by a **Jenkins pipeline** (option B) |

---

## 1. Local deployment with Docker Compose

### Prerequisites
- Docker Engine and the Docker Compose plugin are installed.
- You are logged in to Docker Hub (`docker login`).
- A GitLab `model-repository` exists, and your **public** SSH key is added to your GitLab account. The matching **private** key is on your machine at `~/.ssh/id_rsa`.
- A MinIO image is available locally (the compose file expects `myminio:latest`, built from https://github.com/minio/minio).

### Steps

1. **Build the images.** The tags must match the ones in `docker-compose/docker-compose.yaml` (currently `1.0.1`).
   ```bash
   docker build -t sim-app-frontend:<version> ./frontend
   docker build -t sim-app-backend:<version>  ./backend
   ```

2. **Check the configuration** in `docker-compose/docker-compose.yaml`:
   - the environment variables (MongoDB credentials, GitLab remote URL, MinIO/S3 endpoint and keys)
   - the SSH key volume, which mounts your private key into the backend so it can push to GitLab:
     `${HOME}/.ssh/id_rsa:/root/.ssh/id_rsa:ro`

3. **Start the stack.**
   ```bash
   docker compose -f docker-compose/docker-compose.yaml up
   ```

4. **Open the application.**

   | Service | URL |
   |---|---|
   | Application (through the nginx gateway) | http://localhost:8080 |
   | MinIO console | http://localhost:9001 |
   | Mongo Express | http://localhost:8081 |

5. **Stop the stack.**
   ```bash
   docker compose -f docker-compose/docker-compose.yaml down
   ```
---

## Deploy application on AWS EKS Cluster
<img width="3200" height="2000" alt="sim-platform-architecture" src="https://github.com/user-attachments/assets/a18efff1-cdaf-4324-9b6e-1fec1d772039" />

1. **Terraform** creates the AWS infrastructure (VPC, subnets, EKS cluster `sim-app-cluster` in `eu-central-1`).
2. **Ansible** configures the cluster (ingress-nginx, MongoDB, namespace `sim-app`) and deploys the application from the manifests in `kubernetes/`.

Option A runs these steps by hand. Option B runs them, plus tests and image builds, automatically in Jenkins.

---

### Option A: Manual deployment with Terraform and Ansible
#### Prerequisites
- AWS CLI is installed and configured (`aws configure`)
- Terraform is installed.
- The frontend and backend images are pushed to the private AWS ECR repositories, with the tag set in `ansible/ansible-vars` (`image_version`).
- Ansible and its dependencies are installed:
  ```bash
  ./ansible/ansible-server-config.sh
  ```
- there are two main parts:
#### Step 1: Provision the infrastructure (Terraform)
1. *(Optional)* Override the defaults from `terraform/main.tf` in a `terraform/terraform.tfvars` file:
   ```hcl
   vpc_cidr_block  = "10.0.0.0/16"
   private_subnets = ["10.0.1.0/24", "10.0.2.0/24", "10.0.3.0/24"]
   public_subnets  = ["10.0.10.0/24", "10.0.11.0/24", "10.0.12.0/24"]
   instance_types  = ["t2.large"]
   ```
2. Create the resources:
   ```bash
   cd terraform
   terraform init     # downloads the AWS provider
   terraform apply    # creates the VPC and EKS cluster
   ```
3. Run the playbook:
   ```bash
   cd ansible
   ansible-playbook ansible-playbook-sim-app.yaml
   # if Ansible picks the wrong Python:
   #   -e ansible_python_interpreter=<path_to_python_binary>
   ```

#### Step 2: Configure the cluster and deploy the app (Ansible)
1. Download the kubeconfig for the new cluster:
   ```bash
   aws eks update-kubeconfig --region eu-central-1 --name sim-app-cluster \
       --kubeconfig <kubeconfig_path>
   ```
2. Set these variables in `ansible/ansible-vars`:
   - `kubeconfig_path`: the path from the previous step
   - `ecr_server`, `ecr_backend_repo`, `ecr_frontend_repo`, `image_version`
   - `ecr_password`: get it with `aws ecr get-login-password --region eu-central-1`. It expires after 12 hours. You can pass it with `-e` instead of saving it in the file.

  - install dependencies - run shell script: *./ansible/ansible-server-config.sh*
 
  - Python interpreter can be set as inventory variable:
  *ansible-playbook ansible-playbook-sim-app.yaml -e ansible_python_interpreter=<path_to_python_binary>*

#### Tear down
```bash
cd terraform
terraform destroy
```
---

### Option B: CI/CD with Jenkins
The `Jenkinsfile` runs the whole deployment end to end.

#### Pipeline stages
| # | Stage | What it does |
|---|---|---|
| 1 | init | Initialises the pipeline |
| 2 | test | Creates a venv in `backend/` and runs `pytest` |
| 3 | build static index.html | Runs `npm install` and `npm run build` for the frontend |
| 4 | build and push images | Builds the frontend and backend images and pushes them to AWS ECR with tag `VERSION` |
| 5 | provisioning eks cluster on AWS | Runs `terraform init` and `terraform apply --auto-approve`, then creates the kubeconfig with `aws eks update-kubeconfig` |
| 6 | Copy Ansible files to Ansible Server | Copies `ansible/*`, `kubernetes/*.yaml` and the kubeconfig to the Ansible server with `scp` |
| 7 | Execute Ansible playbook | Runs the playbook on the Ansible server over SSH and passes the ECR password, kubeconfig path, namespace and ECR server |

#### Infrastructure prerequisites

**Jenkins server**
- Jenkins runs as a Docker container (for example on a DigitalOcean droplet).
- These tools are installed inside the Jenkins container (Debian GNU/Linux 13):
  AWS CLI, Node.js and npm, Docker, Terraform, Python 3.12.

**Ansible server**
- An Ubuntu VM (for example a DigitalOcean droplet).
- The tools are installed by running `./ansible/ansible-server-config.sh` on the server.
- AWS credentials are configured on the server (`aws configure`). The kubeconfig needs them to authenticate against EKS.
- The firewall allows SSH connections from the Jenkins server.

#### Jenkins credentials

| Credential ID | Type | Used for |
|---|---|---|
| `aws-ecr-simapp-credentials` | Username / password | Pushing images to ECR, and passing the ECR password to Ansible. **The password expires after 12 hours.** |
| `jenkins-user-aws-access-key-id` | Secret text | Terraform and the AWS CLI |
| `jenkins-user-aws-secret-access-key` | Secret text | Terraform and the AWS CLI |
| `ansible-server-key` | SSH private key | `scp` and SSH to the Ansible server |

#### Jenkinsfile settings to check

In the `environment` block of the `Jenkinsfile`:
- `ANSIBLE_SERVER`: the public IP address of your Ansible server
- `VERSION`: the image tag to build and deploy
- `AWS_ECR_SERVER`: your ECR registry address

### AWS EKS Cluster AutoScaler
- it is an inteligent solution to scale number of worker nodes
- yaml config file: `kubernetes/cluster_autoscaler_autodiscover.yaml`
- the IAM role to allow autoscaling actions is configured in `terraform/main.tf`, this role can be assumed by ServiceAccount running with the Autoscaler Deployment
- define the min, max and desired number of worker nodes in the node-group configuration in `terraform/main.tf`
```hcl
eks_managed_node_groups = {
  eks_ng = {
    ami_type       = "AL2023_x86_64_STANDARD"
    instance_types = var.instance_types   # default ["t2.large"]
    min_size       = 1
    max_size       = 4
    desired_size   = 2
  }
}
```
- autoscaler is deployed in kube-system namespace
- deployment of the cluster autoscaler is already define a **frist play** in the ansible playbook `ansible/ansible-playbook-sim-app.yaml`

**Autoscaler configuration.** These are the container arguments:

| Flag | Meaning |
|---|---|
| `--cloud-provider=aws` | Use the AWS ASG integration. |
| `--node-group-auto-discovery=asg:tag=k8s.io/cluster-autoscaler/enabled,k8s.io/cluster-autoscaler/sim-app-cluster` | Manage every ASG that has both tags. No node group names are hardcoded. |
| `--expander=least-waste` | When several node groups could fit the pending pods, pick the one that leaves the least unused CPU and memory. |
| `--balance-similar-node-groups` | Keep node groups with the same instance type and labels at similar sizes. |
| `--skip-nodes-with-local-storage=false` | Allow scale-down of nodes whose pods use `emptyDir` or `hostPath`. |
| `--skip-nodes-with-system-pods=false` | Allow scale-down of nodes that run `kube-system` pods. |
| `AWS_REGION=eu-central-1` | The region of the ASGs. |


## High Performance Computing Cluster with Terraform

### ParalleCluster API
   ```bash
   cd terraform_hpc/api
   terraform init
   terraform apply
   ```
   
   - It creates a *CloudFormation Stack*, its template is official AWS ParallelCluster API template for version defined in `terraform.tfvars` file
   - from the stack multiple new resources are created:
      1. **LambdaFunction**
       - Checks the YAML ../`terraform_hpc/cluster/config/cluster_config.yaml`, generates the CloudFormation template, saves the config to S3, and starts the stack named `Cluster01`
      2. **APIGateway** - REST API, that exposes AWS ParallelCluster features
      3. **ParallelClusterLambdaRole** 
      - defines what the Lambda may do in AWS: CloudFormation, EC2, DynamoDB, Route 53, S3, logs, and IAM (because of EnableIamAdminAccess)
      4. **ParalleCluster APIUserRole** - can be assumed just to call the API

### Parallel Cluster
   ```bash
   cd terraform_hpc/cluster
   terraform init
   terraform apply
   ```
   - `terraform.tvars` file must be configured
   - `SSH key pair` must exist in the AWS account to access the head node from the ip address of your machine set by variable named `my_ip_address`
   - ParallelClusterAPI name and version must match with pre-configured API in previous step. 

   Following steps are taken:
   1. VPC, Subnets, Internet Gateway, NAT gateway, Route tables, IAM policy to access S3 storage with models and results
   2. Terraform fills in the `cluster_config.yaml` with the subnet IDs, region, your IP and the S3 policy ARN.
   3. The Lambda checks the YAML, generates the template and starts the CloudFormation stack Cluster01
   4. CloudFormation creates:
      - IAM roles: 
         - *HeadNode*: launch and terminate compute instances (for clustermgtd), pass the compute role to them (iam:PassRole), use the cluster's DynamoDB table, update the Route 53 zone, signal CloudFormation, read the config from S3, write CloudWatch logs. Plus additions: AmazonSSMManagedInstanceCore and the S3 policy.
         - *ComputeNodes*: read its config, write logs, a few EC2 lookups. Plus additions: SSM and the S3 policy, which the job uses to download models and upload results.
         - *Lambda CleanUp Roles*: terminate compute nodes and remove DNS records

   - security groups - head node and compute nodes
   - DynamoDB Table
   - head node with public IP within the public subnet
   - head node starts Slurm, NFS and clustermgtd
   - clustermgtd launches the static compute nodes (t3.small, private subnet) from the launch template.The number of dynamic compute nodes can be changed in `cluster_config.yaml`
      
   ### Processes
   #### Cluster Core
   |Process	| Purpose |	If it stops |
   |---|---|---|
   |`slurmctld`	| The Slurm controller: job queue, scheduling, node states|	No new jobs can be submitted or scheduled; sinfo and squeue fail |
   | `clustermgtd`	| Keeps EC2 instances in line with Slurm: launches, replaces and terminates compute nodes	| Broken nodes aren't replaced. After a while the compute nodes' computemgtd notices and shuts the nodes down. |
   |`supervisord`| Starts and watches clustermgtd and other ParallelCluster helpers| clustermgtd isn't restarted if it crashes |
   | `munged` | Slurm authentication: proves messages between slurmctld and slurmd are genuine | Head and compute nodes stop trusting each other, and nodes go down|

   #### Monitoring
   |Process	| Purpose |
   |---|---|
   | `sshd` | SSH logins with access key|
   |`amazon-ssm-agent` | SSM sessions|
   |`amazon-cloudwatch-agent`| Sends the logs (slurmctld, clustermgtd, chef-client…) to CloudWatch |

   #### Quick Heath Check
   - If `slurmctld`, `clustermgtd` and `munged` are all running 
   ```bash
   systemctl status slurmctld munge sshd amazon-ssm-agent
   ```
   ```bash
   pgrep -af clustermgtd
   ```
   - shows the state of the cluster's queues and nodes. If the node is idle, the head node is healthy.
   ```bash
   sinfo
   ```
   #### NFS (Network File System)
   - Long-standing Linux and Unix protocol that lets head node (NFS server) share a folder over the network, so that the compute node (NFS client) can use it.

   - Main shared directories:
     1. `/home`: users' home folders
     2. `/opt/slurm`: the Slurm installation
     3. `/opt/parallelcluster/shared`
     4. `SharedStorage` - /shared - if configured in yaml file

   #### Slurm
   - **Slurm** (Simple Linux Utility for Resource Management) is the job scheduler and resource manager for HPC clusters
   - `slurmctld` and `slurmd` must agree on queues and nodes.
   | Node |	Slurm daemon |
   |---|---|
   | `Head node` |	slurmctld, the controller |
   | `Compute node`	| slurmd, the worker |

   #### Key terms
   | Term |	Meaning | In your cluster |
   |---|---|---|
   | **Partition** | 	A queue, a group of nodes with shared rules | queue1 |
   | **Node** |	One machine that runs jobs	| queue1-st-compute-1 (t3.small) |
   | **Job**	| A unit of work submitted with sbatch or srun | - |
   | **Task** |	One process of a job, often one MPI rank	| --ntasks=2 = two processes |
   | **Job ID**	 | Slurm's number for a job	| Separate from SimFlow's job_id;  --job-name=<job_id> |

   #### Start a test job
   - create `hello_job.sh` file
   ```bash
   #!/bin/bash
   #SBATCH --job-name=hello-test
   #SBATCH --partition=queue1
   #SBATCH --ntasks=1
   #SBATCH --time=00:05:00
   #SBATCH --output=%x-%j.out

   echo "Hello from job $SLURM_JOB_ID"
   echo "Running on: $(hostname)"
   echo "Started:    $(date)"
   sleep 60
   echo "Finished:   $(date)"
   exit 0
   ```
   - submit it:
   ```bash
   cd ~ && sbatch hello_job.sh
   ```
   - watch it:
   ```bash
   squeue
   ```
   ```bash
   watch -n 5 squeue
   ```
   ```bash
   scontrol show job <id>
   ```
   - check the result:
   ```bash
   cat hello-test-<id>.out
   ```

## Connection between application and HPC cluster

The HPC cluster is persistent. It is created once and only scales its compute nodes: Slurm starts a node when a job is queued, and ParallelCluster terminates it after 10 idle minutes.

The application and the cluster communicate in two directions:
- **Backend → cluster:** the backend runs `submit.sh` on the head node through AWS SSM. The script puts the job into the Slurm queue.
- **Cluster → backend:** the job reports its status to `POST /api/jobs/<job_id>/events`, authenticated with the service token.

```
Start Sim ──► backend ──SSM──► head node: submit.sh ──sbatch──► Slurm queue
                 ▲                                                  │
                 │                                         compute node
                 │                                                  ▼
                 └──── RUNNING / COMPLETED / FAILED ◄──── run_job.sh ──► S3 results/<job_id>/
```

The EC2 console shows both systems running side by side: the worker nodes of the EKS node group that run the application, and the two instances of the HPC cluster, the head node (always running) and a compute node (running only while there is work).

<img width="1485" height="414" alt="Screenshot from 2026-12-22 14-24-11" src="https://github.com/user-attachments/assets/6e7d55b4-622d-4770-b8ae-b788e7a0df47" />

### Prerequisites

1. **S3 bucket.** It must exist before the cluster is created; no Terraform in this repository creates it. Set its name in `terraform_hpc/cluster/terraform.tfvars` (`s3_bucket_name`) and in `kubernetes/backend-configmap.yaml`.
2. **Service token in SSM Parameter Store.** Store it as `SecureString` under `/simflow/service-token`. It must be the same token as in `kubernetes/service-token-secret.yaml`, but as **plain text, not base64 encoded**. Kubernetes decodes the secret for the backend; the cluster uses the SSM value as it is.
3. **Scripts in S3.** Upload the scripts from `hpc/` to `s3://<bucket>/cluster-scripts/`. The head node downloads them while it starts:
   ```bash
   aws s3 cp hpc/ s3://<bucket>/cluster-scripts/ --recursive --exclude "*" --include "*.sh" --include "*.py"
   ```
4. **Application URL.** Set `platform_api_url` in `terraform_hpc/cluster/terraform.tfvars` to the application URL followed by `/api`, for example `http://<elb-hostname>/api`. `<elb-hostname>` is the load balancer of the ingress-nginx controller.
5. **Backend permissions and configuration.** The backend role `sim-app-backend-role` (`terraform/main.tf`) has the policy `backend-hpc-submit` to find the head node and run commands on it. `kubernetes/backend-configmap.yaml` sets `hpc_cluster_name` (`Cluster01`), `hpc_submit_enabled` and `hpc_max_nodes`, which must not exceed `MaxCount` in `cluster_config.yaml`.

### Head node setup

The head node prepares itself automatically. When it is created, ParallelCluster runs `head_node_setup.sh` (set as `OnNodeConfigured` in `cluster_config.yaml`):

| Step | Result on the head node |
|---|---|
| 1. Create folders | `/shared/scripts` (scripts) and `/shared/jobs` (job data) |
| 2. Copy scripts from `s3://<bucket>/cluster-scripts/` | all scripts from `hpc/` in `/shared/scripts` |
| 3. Read the token from SSM | `/shared/scripts/platform.env` with the application URL and the token, readable only by `ec2-user` |

**Updating a running cluster:** this happens only once, when the head node is created. If you later change the scripts, the URL or the token, the head node does not notice. Run the setup again by hand:
```bash
sudo /shared/scripts/head_node_setup.sh \
  s3://<bucket>/cluster-scripts/ \
  http://<elb-hostname>/api \
  /simflow/service-token \
  eu-central-1
```

### Scripts in `hpc/`

| Script | Runs on | Purpose |
|---|---|---|
| `head_node_setup.sh` | head node | prepares the folders, copies the scripts, writes `platform.env` |
| `submit.sh` | head node | started by the backend; creates `/shared/jobs/<job_id>/` and submits `run_job.sh` with `sbatch` (once per job) |
| `run_job.sh` | compute node | Slurm job: downloads the model package, checks its SHA-256, unpacks it and runs the solver |
| `mock_solver.sh` | compute node | stands in for LS-DYNA: expects one `.key` file, writes `d3hsp`, `glstat` and `d3plot` files |
| `finish.sh` | compute node | runs when the job ends for any reason: uploads outputs and the Slurm log to `s3://<bucket>/results/<job_id>/` and reports the final status |
| `report.sh`, `make_event.py` | compute node | send one status event to the backend, with retries |

### Job lifecycle

| Status | Set by | Meaning |
|---|---|---|
| `PROVISIONING` | backend | job created from a `READY` model |
| `QUEUED` | backend | `submit.sh` accepted the job; it waits for a compute node |
| `RUNNING` | `run_job.sh` | the job started on a compute node |
| `COMPLETED` / `FAILED` | `finish.sh` | the job ended; results and logs are in S3. The backend sets `FAILED` if submitting fails. |

The first job after an idle period stays `QUEUED` for a few minutes while a compute node starts.

### Data in S3

The application and the cluster share one S3 bucket:

| Prefix | Content | Written by |
|---|---|---|
| `models/<model_id>/revisions/<revision_id>/` | uploaded model packages (`model.zip`) | browser, through a presigned URL |
| `cluster-scripts/` | the scripts from `hpc/` | uploaded at deployment |
| `results/<job_id>/` | simulation outputs, with the Slurm log in `logs/` | `finish.sh` on the compute node |

<img width="1428" height="670" alt="Screenshot from 2026-12-22 13-42-11" src="https://github.com/user-attachments/assets/0595a27f-9037-4f64-97be-285f4bfe4bef" />


Every simulation job writes its results under its own `job_id`. The mock solver produces the typical LS-DYNA outputs: `d3hsp` (run log), `glstat` (global energy data) and the `d3plot` result files.
<img width="1428" height="670" alt="Screenshot from 2026-12-22 13-41-58" src="https://github.com/user-attachments/assets/3a0cb5b2-f9d3-4678-8647-fe2eb951f725" />


<!-- TODO: screenshot of results/<job_id>/ with d3hsp, glstat, d3plot files and logs/ -->
![Results of one simulation job in S3](docs/images/s3-results.png)
