The 3D fire and smoke propagation logic is based on treating air as an **incompressible**, invisible fluid that transports particles and heat. According to the reference, the simulation is divided into solving the fluid motion (velocity) and subsequently using that velocity to advect smoke and fire.

### 1. The Momentum Equation

To calculate the motion of the air driving the fire, the following equation is used:


$$\frac{\partial u}{\partial t} + (u \cdot \nabla)u = -\frac{1}{\rho} \nabla p + f$$

* **$u$ (Velocity):** A 3D vector indicating direction and speed of the air in each grid cell.
* **$t$ (Time):** The time step between simulation frames.
* **$\nabla$ (Nabla):** The operator measuring spatial changes (gradients or divergence).
* **$\rho$ (Mass Density):** The fluid density (assumed constant in this simulation).
* **$p$ (Pressure):** A scalar force that "pushes" the fluid from high-pressure to low-pressure zones to maintain incompressibility.
* **$f$ (External Forces):** Includes gravity and, crucially, **buoyancy**.

### 2. Smoke-Specific Logic (Buoyancy)

Smoke rises due to thermal lift. To simulate this in C++, a vertical force ($f_{buoy}$) based on temperature must be applied:


$$f_{buoy} = (A \cdot \text{Temperature} - B \cdot \text{Density}) \cdot z$$

* **$A$ and $B$:** Tuning constants to adjust the lift intensity.
* **$z$:** The upward unit vector ($0,0,1$ in 3D).

### 3. Fire-Specific Logic (Reaction Coordinate)

For fire, the article introduces the **Reaction Coordinate** ($Y$), which measures fuel life:


$$\frac{\partial Y}{\partial t} + (u \cdot \nabla)Y = -k$$

* **$Y$:** A value ranging from **1** (recent ignition) to **0** (depleted fuel).
* **$k$:** A decay constant defining the rate of fire consumption.
* **$(u \cdot \nabla)Y$:** Represents **advection**, describing how the velocity field ($u$) carries the fire through the environment.

---

### Recommendations for C++ (Core Logic)

* **Eulerian Discretization:** Divide the 3D environment into a **grid** of cubic cells. Each cell is a structure storing velocity, pressure, density, temperature, and the reaction coordinate.
* **MacCormack Scheme:** Avoid the simple semi-Lagrangian method to prevent "blurry" fire visuals. Implement the **MacCormack scheme** in C++, which performs forward and backward advection to correct errors and maintain sharp flames.
* **Jacobi Pressure Solver:** Use the **Jacobi iterative method** to resolve pressure and ensure fluid incompressibility. In C++, this involves a loop updating each cell's value by averaging its six neighbors (Up, Down, Left, Right, Front, Back).
* **Memory Optimization:** Use **16-bit floating point** for data storage in textures or arrays, but perform mathematical calculations in **32-bit** to prevent accumulated floating-point errors.

---