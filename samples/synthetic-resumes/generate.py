"""Generate synthetic resumes (fictional people) for local e2e and eval fixtures."""
import sys, fitz
OUT = sys.argv[1]
R = [
 ("Priya Nair","priya.nair@mailbox.example","Senior Backend Engineer, 6 years",
  ["Fintrail Payments (2021-now): Senior Backend Engineer. Built payment APIs in Python/FastAPI serving 4k req/s; PostgreSQL schema design and query tuning; Celery + Redis job pipeline for settlements; pytest suite of 1,200 tests; Docker on AWS ECS.",
   "Kart.io (2018-2021): Backend Engineer. Django REST services, PostgreSQL, RabbitMQ workers; mentored 3 junior engineers."],
  "Python, FastAPI, Django, PostgreSQL, Celery, Redis, Docker, AWS, pytest, GitHub Actions","B.E. Computer Engineering, Pune University, 2018"),
 ("Arjun Mehta","arjun.mehta@mailbox.example","Backend Developer, 4 years",
  ["LogiCore (2022-now): Backend Developer. Flask and FastAPI microservices; PostgreSQL; RQ background jobs; unit tests with pytest; deployed with Docker.",
   "Freelance (2020-2022): Built Django sites and REST APIs for small businesses."],
  "Python, Flask, FastAPI, PostgreSQL, Redis, Docker, pytest","B.Tech IT, Nirma University, 2020"),
 ("Sara Thomas","sara.thomas@mailbox.example","ML Engineer, 3 years",
  ["VisionLabs (2022-now): ML Engineer. Trained PyTorch models; built a FastAPI inference service; pgvector semantic search over 2M documents; LLM RAG prototype with OpenAI.",
   "Research intern (2021): NLP experiments in Jupyter."],
  "Python, PyTorch, FastAPI, pgvector, OpenAI API, LangChain, Docker","M.Tech AI, IIT Madras, 2022"),
 ("Rohan Kulkarni","rohan.k@mailbox.example","Frontend Engineer, 5 years",
  ["PixelWorks (2020-now): Frontend Engineer. React and Next.js apps, TypeScript, design systems, Storybook; some Node.js APIs.",
   "WebStudio (2019-2020): UI developer, HTML/CSS/JavaScript."],
  "React, Next.js, TypeScript, Node.js, CSS, Jest","B.Sc Computer Science, Mumbai University, 2019"),
 ("Neha Iyer","neha.iyer@mailbox.example","Junior Python Developer, 1 year",
  ["DataNest (2025-now): Junior Developer. Wrote Python scripts and small Django views; SQL reports in MySQL.",
   "College project: todo app with Flask and SQLite."],
  "Python, Django, MySQL, Git","B.Tech CSE, VIT, 2025"),
 ("Vikram Rao","vikram.rao@mailbox.example","Staff Engineer, 11 years",
  ["CloudScale (2017-now): Staff Engineer. Led platform team of 8; designed event-driven backend in Python and Go; PostgreSQL at 5 TB; Kafka; Kubernetes; on-call lead; mentoring and hiring.",
   "Infosys (2014-2017): Senior Engineer, Java Spring services.",
   "TCS (2013-2014): Engineer."],
  "Python, Go, PostgreSQL, Kafka, Kubernetes, AWS, Terraform, Celery, Redis, pytest","B.E. Electronics, NIT Trichy, 2013"),
 ("Fatima Sheikh","fatima.s@mailbox.example","DevOps Engineer, 4 years",
  ["InfraOps (2021-now): DevOps Engineer. Terraform on AWS, GitHub Actions CI/CD, Docker and Kubernetes; wrote Python automation scripts; managed PostgreSQL backups.",
   "HostPro (2020-2021): Linux sysadmin."],
  "AWS, Terraform, Docker, Kubernetes, GitHub Actions, Python, Bash, PostgreSQL","B.Tech IT, Anna University, 2020"),
 ("Karan Desai","karan.desai@mailbox.example","Backend Engineer, 3 years",
  ["ShopSphere (2023-now): Backend Engineer. FastAPI services with SQLAlchemy and Alembic on PostgreSQL; Celery workers for order emails; integrated OpenAI for product tagging; 80% pytest coverage; Docker Compose and GitHub Actions.",
   "Startup internship (2022): Django REST APIs."],
  "Python, FastAPI, SQLAlchemy, PostgreSQL, Celery, Redis, OpenAI API, Docker, pytest, GitHub Actions","B.Tech CSE, DAIICT, 2023"),
]
for name,email,title,exp,skills,edu in R:
    d=fitz.open(); p=d.new_page()
    y=50
    def line(t,size=11,bold=False):
        global y
        rect=fitz.Rect(50,y,545,y+200)
        h=p.insert_textbox(rect,t,fontsize=size,fontname="hebo" if bold else "helv")
        used=200-h if h>=0 else 40
        y+=used+6
    line(name,18,True); line(f"{title} | {email} | Bengaluru, India",10)
    line("Experience",13,True)
    for e in exp: line("- "+e)
    line("Skills",13,True); line(skills)
    line("Education",13,True); line(edu)
    fn=f"{OUT}/{name.lower().replace(' ','_')}.pdf"; d.save(fn); print(fn)
