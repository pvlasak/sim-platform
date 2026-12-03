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
   - ready made CloudFormation template creates a stack:
   1. AWS ParallelCluster API 
   2. AWS ParallelCluster Policies - what cluster is allowed to do:
      IAM managed policies describing what ParallelCluster may do: a) create clusters (EC2, CloudFormation, DynamoDB, Route 53…), 
      b)build images, 
      c) because of EnableIamAdminAccess = "true", create and manage IAM roles for clusters
